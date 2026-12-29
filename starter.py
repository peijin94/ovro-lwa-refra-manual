from __future__ import annotations

import json
import os
import traceback
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from threading import Lock
from typing import Annotated, Any, Dict, List, Literal, Tuple
from urllib.parse import quote, unquote

import h5py
import numpy as np
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, FiniteFloat
from skimage import measure

from auto_fit import refraction_fit_param
from corrections import CorrectionTable, PARAM_KEYS, filename_time, normalize_time
from solar_context import nearest
from util import recover_fits_from_h5

smart_refra = import_module("smart-refra.track")
DATA_DIR = Path(__file__).parent / "data"
FRONTEND_DIST = Path(__file__).parent / "frontend" / "dist"
DEFAULT_OUTFILE = Path(os.getenv("OUTFILE", "manual_corr.csv"))
OUTFILE_PATH: Path = DEFAULT_OUTFILE

app = FastAPI(title="Contour Backend", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _version(path: Path) -> tuple[int, ...]:
  info = path.stat()
  return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@lru_cache(maxsize=1)
def _decode(path: Path, version: tuple[int, ...]):
  meta, data = recover_fits_from_h5(str(path), return_data=True)
  data.setflags(write=False)
  return meta, data


_hdf_lock = Lock()


def _decoded_cube(path: Path):
  # lru_cache alone may decode the same cold entry twice on concurrent requests.
  path = path.resolve()
  with _hdf_lock:
    return _decode(path, _version(path))


def _load_image_cube_from_hdf5(hdf5_path: Path) -> Tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None]:
  return _image_arrays(*_decoded_cube(hdf5_path))


def _image_arrays(meta, data) -> Tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None]:
  """
  Extract Stokes I and its axes from one decoded observation.

  Returns (freqs_hz, data, x_coords, y_coords) where:
    - data has shape (channel, y, x)
    - x_coords, y_coords are 1D coordinate arrays for the image axes in
      physical units (e.g. arcsec) if available, otherwise None.
  """
  # recover_fits_from_h5 returns data with shape (pol, channel, y, x)
  if data.ndim != 4:
    raise ValueError(f"Expected recovered data with 4 dims (pol, ch, y, x), got shape {data.shape}")

  # Use first polarization for now
  cube = np.asarray(data[0], dtype=float)  # (channel, y, x)

  # Frequencies are provided in the metadata produced by recover_fits_from_h5
  if "cfreqs" in meta:
    freqs_hz = np.asarray(meta["cfreqs"], dtype=float).reshape(-1)
  else:
    # Fallback: evenly spaced 20–80 MHz
    n_ch = cube.shape[0]
    freqs_hz = np.linspace(20e6, 80e6, n_ch)

  # Try to derive physical x/y coordinate axes.
  ny, nx = cube.shape[1], cube.shape[2]
  x_coords: np.ndarray | None = None
  y_coords: np.ndarray | None = None

  # 1) Prefer WCS-style information in the FITS header (single set of
  #    parameters shared by all channels).
  header = meta.get("header")
  if header is not None:
    cdelt1 = header.get("CDELT1")
    cdelt2 = header.get("CDELT2")
    crval1 = header.get("CRVAL1")
    crval2 = header.get("CRVAL2")
    crpix1 = header.get("CRPIX1")
    crpix2 = header.get("CRPIX2")
    if None not in (cdelt1, cdelt2, crval1, crval2, crpix1, crpix2):
      # FITS uses 1-based pixel coordinates. Here CDELT/CRVAL are already in
      # arcsec, so we do not apply any extra scaling.
      i = np.arange(nx, dtype=float) + 1.0
      j = np.arange(ny, dtype=float) + 1.0
      x_coords = (i - crpix1) * cdelt1 + crval1
      y_coords = (j - crpix2) * cdelt2 + crval2

  # 2) If no WCS, fall back to searching for 1D arrays in meta whose length
  #    matches the image axes.
  if x_coords is None or y_coords is None:
    for key, value in meta.items():
      if key == "header":
        continue
      arr = np.asarray(value)
      if arr.ndim != 1:
        continue
      if arr.shape[0] == nx and x_coords is None:
        x_coords = arr.astype(float)
      elif arr.shape[0] == ny and y_coords is None:
        y_coords = arr.astype(float)

  return freqs_hz, cube, x_coords, y_coords


def _channel_stats(image: np.ndarray) -> tuple[float | None, float | None]:
  """Return the finite image peak (K) and its SNR, independently.

  Image row index increases with sky y, and the contour plot puts larger y
  at the top, so the upper-right corner is the last 10% of rows and columns.
  """
  if image.ndim != 2 or image.size == 0:
    return None, None
  valid = np.isfinite(image)
  if not valid.any():
    return None, None
  peak = float(np.max(image if valid.all() else image[valid]))
  ny, nx = image.shape
  n_y = max(1, int(np.ceil(0.10 * ny)))
  n_x = max(1, int(np.ceil(0.10 * nx)))
  corner = np.asarray(image[ny - n_y :, nx - n_x :], dtype=float)
  finite = corner[np.isfinite(corner)]
  if finite.size == 0:
    return peak, None
  rms = float(np.sqrt(np.mean(np.square(finite))))
  if not np.isfinite(rms) or rms <= 0.0:
    return peak, None
  return peak, peak / rms


def _channel_snr(image: np.ndarray) -> float | None:
  return _channel_stats(image)[1]


def _channel_metadata(index: int, freq_hz: float, image: np.ndarray) -> Dict[str, Any]:
  peak, snr = _channel_stats(image)
  return {
    "id": f"ch{index:04d}",
    "index": index,
    "freqHz": float(freq_hz),
    "peakTbK": peak,
    "snr": snr,
  }


def _build_multi_channel_contours(
    freqs_hz: np.ndarray,
    data: np.ndarray,
    x_coords: np.ndarray | None,
    y_coords: np.ndarray | None,
    base_contour_value: float,
    value_power_index: float,
    max_channels: int | None = None,
    channel_indices: List[int] | None = None,
) -> Dict[str, Any]:
  """
  Build the MultiChannelData dict expected by the frontend.

  When ``channel_indices`` is given, contours are computed only for those
  channels. Channel metadata is still limited to the returned channels.
  """
  # data shape: (channel, y, x)
  if data.ndim != 3:
    raise ValueError(f"Expected data with 3 dims (ch, y, x), got shape {data.shape}")

  n_ch, ny, nx = data.shape

  freqs_arr = np.asarray(freqs_hz, dtype=float).reshape(-1)

  if channel_indices is None:
    n_use = n_ch if max_channels is None else min(n_ch, max_channels)
    indices = list(range(n_use))
  else:
    indices = []
    seen = set()
    for ch_idx in channel_indices:
      if ch_idx < 0 or ch_idx >= n_ch:
        raise ValueError(f"Channel index out of range: {ch_idx}")
      if ch_idx not in seen:
        indices.append(ch_idx)
        seen.add(ch_idx)

  # Reference frequency for scaling contour value.
  freq0 = float(freqs_arr[0]) if freqs_arr.size > 0 else 1.0

  channels: List[Dict[str, Any]] = []
  contours: List[Dict[str, Any]] = []

  for ch_idx in indices:
    image = data[ch_idx, :, :]
    channel = _channel_metadata(ch_idx, freqs_arr[ch_idx], image)
    channels.append(channel)
    chan_id = channel["id"]

    # skimage.measure.find_contours uses (row, col) ~= (y, x)
    # Per-channel contour level:
    #   level(f) = base_contour_value * (f / freq0) ** R
    freq_hz = float(freqs_arr[ch_idx])
    if freq0 != 0.0:
      local_level = base_contour_value * (freq_hz / freq0) ** value_power_index
    else:
      local_level = base_contour_value

    paths = measure.find_contours(image, level=local_level)

    for path in paths:
      # path: (N, 2) of (y, x) in pixel indices
      y_pix = path[:, 0]
      x_pix = path[:, 1]

      # Map pixel coordinates into physical coordinates if available from
      # the metadata; otherwise use pixel indices directly.
      if x_coords is not None:
        x_vals = np.interp(x_pix, np.arange(nx, dtype=float), x_coords)
      else:
        x_vals = x_pix
      if y_coords is not None:
        y_vals = np.interp(y_pix, np.arange(ny, dtype=float), y_coords)
      else:
        y_vals = y_pix

      points = [{"x": float(xv), "y": float(yv)} for xv, yv in zip(x_vals, y_vals)]

      contours.append(
        {
          "channelId": chan_id,
          "level": float(local_level),
          "points": points,
        }
      )

  all_x = [p["x"] for c in contours for p in c["points"]]
  all_y = [p["y"] for c in contours for p in c["points"]]

  if all_x and all_y:
    spatial_extent = {
      "xMin": float(min(all_x)),
      "xMax": float(max(all_x)),
      "yMin": float(min(all_y)),
      "yMax": float(max(all_y)),
    }
  else:
    spatial_extent = {"xMin": 0.0, "xMax": 0.0, "yMin": 0.0, "yMax": 0.0}

  return {
    "channels": channels,
    "contours": contours,
    "spatialExtent": spatial_extent,
  }


class OutputFileRequest(BaseModel):
  path: str


class UpdateHeaderRequest(BaseModel):
  filename: str


class CommitParamsRequest(UpdateHeaderRequest):
  px0: FiniteFloat
  py0: FiniteFloat
  px1: FiniteFloat
  py1: FiniteFloat


class SmartRequest(BaseModel):
  files: list[str] = Field(min_length=1)
  mode: Literal["disk", "csv"]
  maxSpan: FiniteFloat = Field(default=smart_refra.MAX_SPAN, gt=0)
  maxGap: FiniteFloat | None = Field(default=None, gt=0)


class Proposal(CommitParamsRequest):
  time: str


class SmartCommit(BaseModel):
  rows: list[Proposal] = Field(min_length=1)
  anchors: list[Proposal] = Field(default_factory=list)


@dataclass(frozen=True)
class Paths:
  root: Path
  outfile: Path


def _paths(request: Request) -> Paths:
  # Browser tabs send both paths explicitly on each request. Cookie fallback
  # keeps the original set-then-get workflow for individual API clients.
  def path(name: str, default: Path) -> Path:
    encoded = request.headers.get(f"x-{name}", request.cookies.get(name, ""))
    return (Path(unquote(encoded)) if encoded else default).expanduser().resolve()

  root = path("data-root", DATA_DIR)
  outfile = path("output-file", OUTFILE_PATH)
  if root != DATA_DIR.resolve() and not root.is_dir():
    raise HTTPException(400, f"Data directory does not exist: {root}")
  if outfile.exists() and not outfile.is_file():
    raise HTTPException(400, f"Invalid output file: {outfile}")
  return Paths(root, outfile)


Selection = Annotated[Paths, Depends(_paths)]
_csv_lock = Lock()


@app.get("/api/data-root")
def get_data_root(paths: Selection):
  return {"dataRoot": str(paths.root)}


@app.post("/api/data-root")
def set_data_root(req: OutputFileRequest, response: Response):
  root = Path(req.path).expanduser().resolve()
  if not root.is_dir():
    raise HTTPException(400, f"Data directory does not exist: {root}")
  response.set_cookie("data-root", quote(str(root)), httponly=True, samesite="strict")
  return {"dataRoot": str(root)}


@app.get("/api/output-file")
def get_output_file(paths: Selection):
  return {"outputFile": str(paths.outfile)}


@app.post("/api/output-file")
def set_output_file(req: OutputFileRequest, response: Response):
  path = Path(req.path).expanduser().resolve()
  if path.exists() and not path.is_file():
    raise HTTPException(400, f"Invalid output file: {path}")
  response.set_cookie("output-file", quote(str(path)), httponly=True, samesite="strict")
  return {"outputFile": str(path)}


def _resolve_data_file(root: Path, filename: str) -> Path:
  requested = Path(filename)
  if requested.is_absolute() or ".." in requested.parts:
    raise HTTPException(400, f"Invalid filename: {filename}")
  path = (root / requested).resolve()
  if not path.is_relative_to(root) or not path.is_file():
    raise HTTPException(404, f"HDF5 file not found: {filename}")
  return root / requested


def _data_files(root: Path) -> list[Path]:
  if not root.is_dir():
    return []
  return sorted(p for p in root.iterdir() if p.suffix.lower() in {".hdf", ".hdf5", ".h5"}
                and p.is_file() and p.resolve().is_relative_to(root))


@app.get("/api/files")
def list_hdf_files(paths: Selection):
  return {"files": [p.name for p in _data_files(paths.root)]}


@lru_cache(maxsize=4096)
def _file_info(path: Path, version: tuple[int, ...]):
  """Cache only small scalar metadata, keyed by file identity and modification."""
  # Only read the attributes needed by the timeline. Missing frequency or
  # cube-shape metadata must not change the frame's timestamp.
  header = {}
  try:
    with _hdf_lock, h5py.File(path, "r") as handle:
      attrs = handle["ch_vals"].attrs
      for name in ("DATE-OBS", *PARAM_KEYS):
        header[name] = attrs.get(name.upper(), attrs.get(name.lower()))
  except (OSError, KeyError, TypeError, ValueError):
    # A damaged cube must not hide the rest of the directory.
    traceback.print_exc()
  date = header.get("DATE-OBS")
  if isinstance(date, bytes):
    date = date.decode("ascii", errors="replace")
  time = normalize_time(str(date)) or filename_time(path.name)
  params = {k: _finite_or_none(header.get(k)) for k in PARAM_KEYS}
  product = next((p for p in ("mfs", "fch") if f".lev1_{p}_" in path.name
                  and path.name.endswith("image_I.hdf")), None)
  return {"name": path.name, "time": time, "params": params, "smartProduct": product}


def _catalog(root: Path):
  return [_file_info(p, _version(p)) for p in _data_files(root)]


def _observation_time(root: Path, filename: str) -> str:
  path = _resolve_data_file(root, filename)
  time = _file_info(path, _version(path))["time"]
  if not time:
    raise HTTPException(422, f"No DATE-OBS or filename timestamp for {filename}")
  return time


def _table(paths: Paths, files=None) -> CorrectionTable:
  if files is None:
    files = _catalog(paths.root)
  return CorrectionTable(paths.outfile, (f["time"] for f in files if f["time"]))


@app.get("/api/workspace")
def workspace(paths: Selection):
  files = _catalog(paths.root)
  return {
    "dataRoot": str(paths.root), "outputFile": str(paths.outfile),
    "files": files, "rows": list(_table(paths, files).rows.values()),
  }


@app.get("/api/file-times")
def file_times(paths: Selection):
  return {"files": _catalog(paths.root)}


@app.get("/api/context")
def solar_context(paths: Selection, filename: str, source: Literal["aia304", "lasco-c2"]):
  """Fetch one layer so a slow or missing source doesn't block the other."""
  time = _observation_time(paths.root, filename)
  try:
    return nearest(paths.root, source, time).payload()
  except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
    raise HTTPException(502, f"Cannot load {source} for {time} UTC: {exc}") from exc


@app.get("/api/param-series")
def param_series(paths: Selection):
  return {"rows": list(_table(paths).rows.values())}


@app.get("/api/committed-times")
def committed_times(paths: Selection):
  return {"times": list(_table(paths).rows)}


@app.post("/api/load-params")
def load_params(req: OutputFileRequest, paths: Selection):
  time = _observation_time(paths.root, req.path)
  row = _table(paths).rows.get(time)
  if row is None:
    return {"found": False}
  return {"found": True, **{k: row[k] for k in PARAM_KEYS}}


@app.post("/api/commit-params")
def commit_params(req: CommitParamsRequest, paths: Selection):
  time = _observation_time(paths.root, req.filename)
  # Serialize read/modify/replace for tabs intentionally sharing one CSV.
  with _csv_lock:
    _table(paths).commit(time, {k: getattr(req, k) for k in PARAM_KEYS})
  return {"ok": True, "time": time, "outputFile": str(paths.outfile)}


@app.post("/api/uncommit")
def uncommit(req: UpdateHeaderRequest, paths: Selection):
  time = _observation_time(paths.root, req.filename)
  with _csv_lock:
    if not _table(paths).remove(time):
      raise HTTPException(404, f"No committed row for {time}.")
  return {"ok": True, "time": time}


def _write_params_to_header(path: Path, row: dict) -> None:
  with _hdf_lock, h5py.File(path, "r+") as f:
    if "ch_vals" not in f:
      raise HTTPException(400, f"Not a refraction image cube: {path.name}")
    for key in PARAM_KEYS:
      f["ch_vals"].attrs[key.upper()] = float(row[key])


@app.post("/api/update-header")
def update_header(req: UpdateHeaderRequest, paths: Selection):
  time = _observation_time(paths.root, req.filename)
  row = _table(paths).rows.get(time)
  if row is None:
    raise HTTPException(404, f"No committed CSV row for {time}. Commit first.")
  _write_params_to_header(_resolve_data_file(paths.root, req.filename), row)
  return {"ok": True, "time": time}


@app.post("/api/update-all-headers")
def update_all_headers(paths: Selection):
  files = _catalog(paths.root)
  table = _table(paths, files)
  updated, skipped = [], []
  for entry in files:
    name = entry["name"]
    row = table.rows.get(entry["time"])
    if row is None:
      skipped.append(name)
      continue
    _write_params_to_header(_resolve_data_file(paths.root, name), row)
    updated.append(name)
  return {"updated": updated, "skipped": skipped}


@app.get("/api/browse")
def browse(paths: Selection, path: str = Query("")) -> Dict[str, Any]:
  """List subdirectories and CSV files under a server-side directory."""
  if path:
    target = Path(path).expanduser()
  else:
    default = paths.outfile.parent
    target = default if default.is_dir() else Path.home()
  try:
    resolved = target.resolve()
  except Exception as exc:
    raise HTTPException(status_code=400, detail=f"Cannot resolve path: {exc}") from exc
  if not resolved.is_dir():
    raise HTTPException(status_code=400, detail=f"Not a directory: {path or str(resolved)}")
  dirs: List[str] = []
  csvs: List[str] = []
  try:
    for child in resolved.iterdir():
      if child.is_dir():
        if not child.name.startswith("."):
          dirs.append(child.name)
      elif child.is_file() and child.suffix.lower() == ".csv":
        csvs.append(child.name)
  except PermissionError as exc:
    raise HTTPException(status_code=403, detail=f"Cannot list directory: {exc}") from exc
  parent = str(resolved.parent) if resolved.parent != resolved else None
  return {"cwd": str(resolved), "parent": parent, "dirs": sorted(dirs), "csvs": sorted(csvs)}


def _finite_or_none(v: Any) -> float | None:
  try:
    value = float(v)
    return value if np.isfinite(value) else None
  except (TypeError, ValueError):
    return None


def _solar_radius_arcsec(meta) -> float | None:
  radius = _finite_or_none((meta.get("header") or {}).get("RSUN_OBS"))
  return radius if radius is not None and radius > 0 else None


def _smart_inputs(paths: Paths, names: list[str]):
  catalog = _catalog(paths.root)
  by_name = {f["name"]: f for f in catalog}
  if any(n not in by_name or not by_name[n]["time"] for n in names):
    raise HTTPException(422, "Choose timestamped files in the selected folder.")
  products = {by_name[n]["smartProduct"] for n in names}
  if None in products or len(products) != 1:
    raise HTTPException(422, "Choose one Level 1 Stokes I series, MFS or FCH.")
  times = {n: by_name[n]["time"] for n in names}
  if len(set(times.values())) != len(names):
    raise HTTPException(422, "Smart-refra requires one file per observation time.")
  return catalog, times


@app.post("/api/smart-refra")
def preview_smart_refra(req: SmartRequest, paths: Selection):
  """Stream read-only progress and estimates. Disconnecting stops iteration."""
  catalog, times = _smart_inputs(paths, req.files)
  obs = sorted((t, paths.root / n) for n, t in times.items())
  filenames = {time: path.name for time, path in obs}
  manual = None
  if req.mode == "csv":
    with _csv_lock:
      manual = _table(paths, catalog).rows
    if sum(t in manual for t in times.values()) < 2:
      raise HTTPException(422, "Select a range with at least two committed anchors.")

  # Limit the image cache to this run. Different tabs can process different
  # versions of a file, and a later run must see any header changes.
  @lru_cache(maxsize=4)
  def loader(path):
    with _hdf_lock:
      return smart_refra.load_image(path)

  def events():
    total = len(obs) * (2 if manual is None else 1)
    try:
      steps = smart_refra.steps(obs, manual, req.maxSpan, req.maxGap, loader)
      for i, (time, result) in enumerate(steps):
        event = {"done": i + 1, "total": total}
        if result is not None:
          params = result.csv_row(time) if result.ab is not None else None
          metrics = {key: _finite_or_none(getattr(result, key))
                     for key in ("weight", "departure", "scatter", "closure", "split")}
          event["row"] = {"time": time, "filename": filenames[time],
                          "status": result.status, "channels": result.channels,
                          "params": params, **metrics}
        yield json.dumps(event, allow_nan=False) + "\n"
    except Exception as exc:
      yield json.dumps({"error": str(exc)}) + "\n"
    finally:
      loader.cache_clear()

  return StreamingResponse(events(), media_type="application/x-ndjson",
                           headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/smart-refra/commit")
def commit_smart_refra(req: SmartCommit, paths: Selection):
  inputs = req.rows + req.anchors
  catalog, times = _smart_inputs(paths, [row.filename for row in inputs])
  if any(times[row.filename] != row.time for row in inputs):
    raise HTTPException(409, "Observation time changed. Reload before saving.")
  with _csv_lock:
    table = _table(paths, catalog)
    for anchor in req.anchors:
      saved = table.rows.get(anchor.time)
      if not saved or any(saved[k] != getattr(anchor, k) for k in PARAM_KEYS):
        raise HTTPException(409, "A CSV anchor changed. Reload and rerun Smart-refra.")
    try:
      table.add_new({row.time: {k: getattr(row, k) for k in PARAM_KEYS} for row in req.rows})
    except ValueError as exc:
      raise HTTPException(409, str(exc)) from exc
  return {"added": len(req.rows)}


@app.post("/api/auto-fit")
def auto_fit_file(req: UpdateHeaderRequest, paths: Selection) -> Dict[str, Any]:
  """Fit refraction params automatically (quiet-Sun center-of-mass vs 1/f^2)."""
  hdf5_path = _resolve_data_file(paths.root, req.filename)
  try:
    meta, data = _decoded_cube(hdf5_path)
    if not isinstance(meta, dict):
      raise ValueError("No metadata recovered from file")
    record = refraction_fit_param(data=data, meta=meta)
  except Exception as exc:
    traceback.print_exc()
    raise HTTPException(status_code=500, detail=f"Auto fit failed: {exc}") from exc
  return {
    "px0": _finite_or_none(record.get("px0")),
    "py0": _finite_or_none(record.get("py0")),
    "px1": _finite_or_none(record.get("px1")),
    "py1": _finite_or_none(record.get("py1")),
    "nUsed": int(record.get("n_used", 0)),
    "nRequired": int(record.get("n_required", 0)),
  }


@app.get("/api/contours")
def get_contours(
    paths: Selection,
    filename: str = Query(..., description="HDF5 file name under the data/ directory"),
    contour_value: float = Query(1e6, description="Base contour value at reference frequency"),
    value_power_index: float = Query(0.0, description="Power index R in (freq/freq0)**R"),
    max_channels: int | None = Query(
      128,
      ge=1,
      description="Maximum number of channels to include (starting from 0)",
    ),
    channels: str | None = Query(
      None,
      description="Comma-separated channel indices. When set, contours are computed only for these channels.",
    ),
) -> Dict[str, Any]:
  """
  Generate multi-channel contour data from an HDF5-compressed observation.

  The frontend expects the JSON structure documented in `frontend/CONTOUR_API.md`.
  """
  hdf5_path = _resolve_data_file(paths.root, filename)

  channel_indices: List[int] | None = None
  if channels is not None:
    try:
      channel_indices = [int(part) for part in channels.split(",") if part.strip() != ""]
    except ValueError as exc:
      raise HTTPException(status_code=400, detail=f"Invalid channels list: {channels}") from exc

  try:
    meta, cube = _decoded_cube(hdf5_path)
    freqs_hz, data, x_coords, y_coords = _image_arrays(meta, cube)
    payload = _build_multi_channel_contours(
      freqs_hz,
      data,
      x_coords,
      y_coords,
      base_contour_value=contour_value,
      value_power_index=value_power_index,
      max_channels=None if channel_indices is not None else max_channels,
      channel_indices=channel_indices,
    )
    payload["solarRadiusArcsec"] = _solar_radius_arcsec(meta)
  except Exception as exc:  # pragma: no cover - error path
    # Log full traceback to help with debugging in development.
    traceback.print_exc()
    raise HTTPException(status_code=500, detail=str(exc)) from exc

  return payload


@app.get("/api/channel-list")
def get_channel_list(
    paths: Selection,
    filename: str = Query(..., description="HDF5 file name under the data/ directory"),
) -> Dict[str, Any]:
  """Return the full peak brightness spectrum and SNR without computing contours."""
  hdf5_path = _resolve_data_file(paths.root, filename)

  try:
    freqs_hz, data, _x_coords, _y_coords = _load_image_cube_from_hdf5(hdf5_path)
  except Exception as exc:
    traceback.print_exc()
    raise HTTPException(status_code=500, detail=str(exc)) from exc

  channels = [_channel_metadata(i, freq, data[i]) for i, freq in enumerate(freqs_hz)]
  return {"channels": channels}


# Serve the built frontend (Vite `npm run build`) from `/`. Registered last
# so `/api/*` routes above take precedence over the SPA fallback.
if FRONTEND_DIST.is_dir():
  app.mount(
    "/assets",
    StaticFiles(directory=FRONTEND_DIST / "assets"),
    name="assets",
  )


  @app.get("/", include_in_schema=False)
  def index() -> FileResponse:
    """Serve the SPA index.html at the root path."""
    return FileResponse(FRONTEND_DIST / "index.html")


  @app.get("/{full_path:path}", include_in_schema=False)
  def frontend_fallback(full_path: str) -> FileResponse:
    """Serve root-level dist files, falling back to index.html for SPA routes."""
    if full_path.startswith("api/"):
      raise HTTPException(status_code=404, detail="Not found")
    dist_root = FRONTEND_DIST.resolve()
    candidate = (FRONTEND_DIST / full_path).resolve()
    try:
      inside = candidate.is_relative_to(dist_root)
    except AttributeError:  # Python < 3.9
      inside = str(candidate).startswith(str(dist_root))
    if inside and candidate.is_file():
      return FileResponse(candidate)
    return FileResponse(FRONTEND_DIST / "index.html")


if __name__ == "__main__":
  import argparse
  import threading
  import webbrowser

  parser = argparse.ArgumentParser(description="OVRO-LWA refraction manual correction backend")
  parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8989")))
  parser.add_argument(
    "--no-browser",
    action="store_true",
    help="Do not open the default browser on startup",
  )
  args = parser.parse_args()

  url = f"http://127.0.0.1:{args.port}"
  if not args.no_browser:
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"Opening {url} in the default browser (use --no-browser to skip)")
  uvicorn.run("starter:app", host="127.0.0.1", port=args.port, reload=True)

