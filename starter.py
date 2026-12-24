from __future__ import annotations

import os
import csv
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple
from datetime import datetime, timezone
import traceback

import h5py
import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from skimage import measure
import uvicorn

from pydantic import BaseModel

from util import recover_fits_from_h5

from auto_fit import refraction_fit_param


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


def _load_image_cube_from_hdf5(hdf5_path: Path) -> Tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None]:
  """
  Load a (channel, y, x) image cube and per-channel frequencies using the
  existing recover_fits_from_h5 helper from util.py.

  Returns (freqs_hz, data, x_coords, y_coords) where:
    - data has shape (channel, y, x)
    - x_coords, y_coords are 1D coordinate arrays for the image axes in
      physical units (e.g. arcsec) if available, otherwise None.
  """
  meta, data = recover_fits_from_h5(str(hdf5_path), return_data=True)  # type: ignore[misc]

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


def _channel_snr(image: np.ndarray) -> float | None:
  """SNR = max(image) / RMS of the upper-right 10% corner.

  Image row index increases with sky y, and the contour plot puts larger y
  at the top, so the upper-right corner is the last 10% of rows and columns.
  Returns None when the peak or corner RMS is not a positive finite number.
  """
  if image.ndim != 2 or image.size == 0:
    return None
  ny, nx = image.shape
  n_y = max(1, int(np.ceil(0.10 * ny)))
  n_x = max(1, int(np.ceil(0.10 * nx)))
  corner = np.asarray(image[ny - n_y :, nx - n_x :], dtype=float)
  finite = corner[np.isfinite(corner)]
  if finite.size == 0 or not np.isfinite(image).any():
    return None
  peak = float(np.nanmax(image))
  rms = float(np.sqrt(np.mean(np.square(finite))))
  if not np.isfinite(peak) or not np.isfinite(rms) or rms <= 0.0:
    return None
  return peak / rms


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
    chan_id = f"ch{ch_idx:04d}"
    channels.append(
      {
        "id": chan_id,
        "index": ch_idx,
        "freqHz": float(freqs_arr[ch_idx]),
      }
    )

    image = data[ch_idx, :, :]
    channels[-1]["snr"] = _channel_snr(image)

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


class CommitParamsRequest(BaseModel):
  filename: str
  px0: float
  py0: float
  px1: float
  py1: float


class DataRootRequest(BaseModel):
  path: str


def _resolve_outfile(path: Path) -> Path:
  path = path.expanduser()
  if not path.is_absolute():
    path = Path.cwd() / path
  path.parent.mkdir(parents=True, exist_ok=True)
  return path


def _timestamp_from_filename(filename: str) -> str:
  """
  Extract a UTC timestamp from the data filename (no trailing Z), falling back to "now" in UTC.

  Expected pattern (from filenames such as
  ovro-lwa-352.lev1_fch_10s.2024-11-21T183806Z.image_I.hdf):

    YYYY-MM-DDTHHMMSSZ
  """
  m = re.search(r"(\d{4}-\d{2}-\d{2}T\d{6}Z)", filename)
  if m:
    token = m.group(1)
    try:
      dt = datetime.strptime(token, "%Y-%m-%dT%H%M%SZ").replace(tzinfo=timezone.utc)
      return dt.strftime("%Y-%m-%dT%H:%M:%S")
    except ValueError:
      pass

  # Fallback: current UTC time (no Z)
  dt_now = datetime.now(timezone.utc)
  return dt_now.strftime("%Y-%m-%dT%H:%M:%S")


def _normalize_time(t: str) -> str:
  """Normalize time string for comparison (strip and remove trailing Z)."""
  return (t or "").strip().rstrip("Z")


def _csv_time(row: Dict[str, str]) -> str | None:
  """Return a second-resolution UTC time from a CSV row, or None."""
  for key in ("Time", "time", "DATE-OBS"):
    raw = (row.get(key) or "").strip()
    if not raw:
      continue
    text = raw.rstrip("Z")
    match = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", text)
    if match:
      return match.group(1)
    match = re.match(r"(\d{4}-\d{2}-\d{2}T\d{6})", text)
    if match:
      try:
        return datetime.strptime(match.group(1), "%Y-%m-%dT%H%M%S").strftime("%Y-%m-%dT%H:%M:%S")
      except ValueError:
        continue
  return None


def _finite_csv_value(row: Dict[str, str], keys: Tuple[str, ...], default: float | None = None) -> float | None:
  """Read the first present column among keys. Missing columns use default."""
  present = [key for key in keys if key in row]
  if not present:
    return default
  raw = row.get(present[0])
  if raw is None or str(raw).strip() == "":
    return None
  try:
    value = float(raw)
  except (TypeError, ValueError):
    return None
  if not np.isfinite(value):
    return None
  return value


def _valid_csv_params(row: Dict[str, str]) -> Dict[str, Any] | None:
  """
  Parse one CSV row into Time/px0/px1/py0/py1 when the values are valid.

  Accepts the manual table columns and the smooth-curve aliases used for this
  event: time, px0_smooth, py0_smooth. px1 and py1 default to 0 when those
  columns are absent. Rows with a blank or non-finite coefficient are skipped.
  """
  timestamp = _csv_time(row)
  if timestamp is None:
    return None
  px0 = _finite_csv_value(row, ("px0", "px0_smooth"))
  py0 = _finite_csv_value(row, ("py0", "py0_smooth"))
  px1 = _finite_csv_value(row, ("px1",), default=0.0)
  py1 = _finite_csv_value(row, ("py1",), default=0.0)
  if px0 is None or py0 is None or px1 is None or py1 is None:
    return None
  return {"Time": timestamp, "px0": px0, "px1": px1, "py0": py0, "py1": py1}


def _valid_csv_rows() -> List[Dict[str, Any]]:
  """Valid parameter rows from the current outfile, in file order."""
  outfile = _resolve_outfile(OUTFILE_PATH)
  if not outfile.exists():
    return []
  rows: List[Dict[str, Any]] = []
  with outfile.open("r", newline="") as f:
    for row in csv.DictReader(f):
      parsed = _valid_csv_params(row)
      if parsed is not None:
        rows.append(parsed)
  return rows


def _csv_write_keys(fieldnames: List[str] | None) -> Dict[str, str]:
  """Column names used when writing params back into an existing CSV."""
  names = list(fieldnames or [])
  def pick(primary: str, alias: str) -> str:
    if primary in names:
      return primary
    if alias in names:
      return alias
    return primary
  return {
    "Time": "Time" if "Time" in names or "time" not in names else "time",
    "px0": pick("px0", "px0_smooth"),
    "py0": pick("py0", "py0_smooth"),
    "px1": "px1",
    "py1": "py1",
  }


def _commit_params_record(timestamp: str, px0: float, py0: float, px1: float, py1: float) -> None:
  """
  Write or update a parameter record in the CSV outfile.
  Time is stored without trailing Z. If a row with the same Time exists, it is updated in place.
  """
  global OUTFILE_PATH
  outfile = _resolve_outfile(OUTFILE_PATH)
  target_norm = _csv_time({"Time": timestamp}) or _normalize_time(timestamp)
  values = {
    "px0": f"{px0:.16e}",
    "px1": f"{px1:.16e}",
    "py0": f"{py0:.16e}",
    "py1": f"{py1:.16e}",
  }

  if not outfile.exists() or outfile.stat().st_size == 0:
    fieldnames = ["Time", "px0", "px1", "py0", "py1"]
    new_row = {"Time": target_norm, **values}
    with outfile.open("w", newline="") as f:
      writer = csv.DictWriter(f, fieldnames=fieldnames)
      writer.writeheader()
      writer.writerow(new_row)
    OUTFILE_PATH = outfile
    return

  with outfile.open("r", newline="") as f:
    reader = csv.DictReader(f)
    fieldnames = list(reader.fieldnames or ["Time", "px0", "px1", "py0", "py1"])
    existing = list(reader)

  keys = _csv_write_keys(fieldnames)
  for key in keys.values():
    if key not in fieldnames:
      fieldnames.append(key)

  rows: List[Dict[str, str]] = []
  updated = False
  for row in existing:
    if _csv_time(row) == target_norm:
      if not updated:
        updated_row = dict(row)
        updated_row[keys["Time"]] = target_norm
        updated_row[keys["px0"]] = values["px0"]
        updated_row[keys["px1"]] = values["px1"]
        updated_row[keys["py0"]] = values["py0"]
        updated_row[keys["py1"]] = values["py1"]
        rows.append(updated_row)
        updated = True
      # skip duplicate rows with same time
    else:
      rows.append(row)

  if not updated:
    new_row = {name: "" for name in fieldnames}
    new_row[keys["Time"]] = target_norm
    new_row[keys["px0"]] = values["px0"]
    new_row[keys["px1"]] = values["px1"]
    new_row[keys["py0"]] = values["py0"]
    new_row[keys["py1"]] = values["py1"]
    rows.append(new_row)

  with outfile.open("w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)

  OUTFILE_PATH = outfile


@app.get("/api/files")
def list_hdf_files() -> Dict[str, Any]:
  """
  List available HDF5/HDF image cubes under the data/ directory.
  """
  if not DATA_DIR.is_dir():
    return {"files": []}

  exts = {".hdf", ".hdf5", ".h5"}
  files = sorted(p.name for p in DATA_DIR.iterdir() if p.is_file() and p.suffix in exts)
  return {"files": files}


@app.get("/api/data-root")
def get_data_root() -> Dict[str, Any]:
  """
  Return the current server-side data directory used to search for HDF files.
  """
  return {"dataRoot": str(DATA_DIR)}


@app.post("/api/data-root")
def set_data_root(req: DataRootRequest) -> Dict[str, Any]:
  """
  Update the server-side data directory used to search for HDF files.
  """
  global DATA_DIR
  new_root = Path(req.path).expanduser()
  if not new_root.is_dir():
    raise HTTPException(status_code=400, detail=f"Data directory does not exist: {new_root}")
  DATA_DIR = new_root
  return {"dataRoot": str(DATA_DIR)}


@app.get("/api/output-file")
def get_output_file() -> Dict[str, Any]:
  """
  Return the current CSV outfile path used for manual corrections.
  """
  global OUTFILE_PATH
  outfile = _resolve_outfile(OUTFILE_PATH)
  return {"outputFile": str(outfile)}


@app.post("/api/output-file")
def set_output_file(req: OutputFileRequest) -> Dict[str, Any]:
  """
  Update the CSV outfile path used for manual corrections.
  """
  global OUTFILE_PATH
  new_path = _resolve_outfile(Path(req.path))
  OUTFILE_PATH = new_path
  return {"outputFile": str(OUTFILE_PATH)}


@app.post("/api/load-params")
def load_params(req: OutputFileRequest) -> Dict[str, Any]:
  """
  Look up previously committed parameters for a given filename timestamp.

  Returns:
    { "found": false } if no matching record exists, otherwise
    {
      "found": true,
      "px0": float,
      "py0": float,
      "px1": float,
      "py1": float,
    }
  """
  outfile = _resolve_outfile(OUTFILE_PATH)
  if not outfile.exists():
    return {"found": False}

  target_ts = _timestamp_from_filename(req.path)
  target_norm = _csv_time({"Time": target_ts}) or _normalize_time(target_ts)

  latest_match: Dict[str, float] | None = None
  for row in _valid_csv_rows():
    if row["Time"] == target_norm:
      latest_match = {
        "px0": float(row["px0"]),
        "py0": float(row["py0"]),
        "px1": float(row["px1"]),
        "py1": float(row["py1"]),
      }

  if latest_match is None:
    return {"found": False}

  return {"found": True, **latest_match}


@app.post("/api/commit-params")
def commit_params(req: CommitParamsRequest) -> Dict[str, Any]:
  """
  Append the current parameter set to the CSV outfile.
  """
  try:
    timestamp = _timestamp_from_filename(req.filename)
    _commit_params_record(timestamp, req.px0, req.py0, req.px1, req.py1)
  except Exception as exc:  # pragma: no cover - error path
    traceback.print_exc()
    raise HTTPException(status_code=500, detail=str(exc)) from exc

  return {"ok": True, "outputFile": str(OUTFILE_PATH)}


@app.get("/api/committed-times")
def committed_times() -> Dict[str, Any]:
  """Return the Time values already committed in the CSV outfile."""
  outfile = _resolve_outfile(OUTFILE_PATH)
  if not outfile.exists():
    return {"times": []}
  times = [row["Time"] for row in _valid_csv_rows()]
  return {"times": times}


def _time_from_header_meta(meta: Dict[str, Any]) -> str | None:
  """Best-effort observation time from HDF header metadata (UTC, no trailing Z)."""
  header = meta.get("header")
  if header is None:
    return None
  for key in ("DATE-OBS", "DATE"):
    try:
      val = header.get(key)
    except Exception:
      continue
    if not val:
      continue
    text = str(val).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
      try:
        return datetime.strptime(text, fmt).strftime("%Y-%m-%dT%H:%M:%S")
      except ValueError:
        continue
    try:
      return datetime.fromisoformat(text).strftime("%Y-%m-%dT%H:%M:%S")
    except ValueError:
      continue
  return None


def _time_from_filename_only(filename: str) -> str | None:
  """Timestamp from the filename pattern, or None (no 'now' fallback)."""
  m = re.search(r"(\d{4}-\d{2}-\d{2}T\d{6}Z)", filename)
  if not m:
    return None
  try:
    dt = datetime.strptime(m.group(1), "%Y-%m-%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S")
  except ValueError:
    return None


PARAM_KEYS = ("px0", "py0", "px1", "py1")


def _params_from_header_meta(meta: Dict[str, Any]) -> Dict[str, float | None]:
  """Best-effort refraction params (px0/py0/px1/py1) from HDF header metadata."""
  found: Dict[str, float | None] = {k: None for k in PARAM_KEYS}
  header = meta.get("header")
  sources: List[Any] = []
  if header is not None:
    sources.append(header)
  sources.append(meta)
  for key in PARAM_KEYS:
    for source in sources:
      for variant in (key, key.upper()):
        try:
          raw = source.get(variant) if hasattr(source, "get") else None
        except Exception:
          raw = None
        if raw is None:
          continue
        try:
          found[key] = float(raw)
        except (TypeError, ValueError):
          continue
        break
      if found[key] is not None:
        break
  return found


@app.get("/api/file-times")
def file_times() -> Dict[str, Any]:
  """List HDF files with per-file observation times and header params."""
  if not DATA_DIR.is_dir():
    return {"files": []}
  exts = {".hdf", ".hdf5", ".h5"}
  names = sorted(p.name for p in DATA_DIR.iterdir() if p.is_file() and p.suffix in exts)
  out: List[Dict[str, Any]] = []
  for name in names:
    timestamp: str | None = None
    header_params: Dict[str, float | None] = {k: None for k in PARAM_KEYS}
    try:
      meta = recover_fits_from_h5(str(DATA_DIR / name), return_meta_only=True)
      if isinstance(meta, dict):
        timestamp = _time_from_header_meta(meta)
        header_params = _params_from_header_meta(meta)
    except Exception:
      traceback.print_exc()
    if timestamp is None:
      timestamp = _time_from_filename_only(name)
    out.append({"name": name, "time": timestamp, "params": header_params})
  return {"files": out}


@app.get("/api/param-series")
def param_series() -> Dict[str, Any]:
  """Return committed CSV rows with numeric params for series plots."""
  outfile = _resolve_outfile(OUTFILE_PATH)
  if not outfile.exists():
    return {"rows": []}
  return {"rows": _valid_csv_rows()}


class UpdateHeaderRequest(BaseModel):
  filename: str


def _resolve_data_file(filename: str) -> Path:
  """Resolve a data filename under DATA_DIR, guarding against traversal."""
  requested = Path(filename)
  if requested.is_absolute() or ".." in requested.parts:
    raise HTTPException(status_code=400, detail=f"Invalid filename: {filename}")
  hdf5_path = (DATA_DIR / requested).resolve()
  try:
    inside = hdf5_path.is_relative_to(DATA_DIR.resolve())
  except AttributeError:  # Python < 3.9
    inside = str(hdf5_path).startswith(str(DATA_DIR.resolve()))
  if not inside or not hdf5_path.is_file():
    raise HTTPException(status_code=404, detail=f"HDF5 file not found: {filename}")
  return hdf5_path


def _read_csv_rows() -> List[Dict[str, str]]:
  """Read raw CSV rows (empty when no outfile exists yet)."""
  outfile = _resolve_outfile(OUTFILE_PATH)
  if not outfile.exists():
    return []
  with outfile.open("r", newline="") as f:
    return list(csv.DictReader(f))


def _lookup_csv_row(timestamp: str) -> Dict[str, Any] | None:
  target = _csv_time({"Time": timestamp}) or _normalize_time(timestamp)
  latest: Dict[str, Any] | None = None
  for row in _valid_csv_rows():
    if row["Time"] == target:
      latest = row
  return latest


def _write_params_to_header(hdf5_path: Path, px0: float, py0: float, px1: float, py1: float) -> None:
  """Store refraction params as PX0/PY0/PX1/PY1 attrs on the ch_vals group."""
  with h5py.File(hdf5_path, "r+") as f:
    if "ch_vals" not in f:
      raise HTTPException(status_code=400, detail=f"Not a refraction image cube: {hdf5_path.name}")
    grp = f["ch_vals"]
    grp.attrs["PX0"] = float(px0)
    grp.attrs["PY0"] = float(py0)
    grp.attrs["PX1"] = float(px1)
    grp.attrs["PY1"] = float(py1)


@app.post("/api/update-header")
def update_header(req: UpdateHeaderRequest) -> Dict[str, Any]:
  """Write the CSV-committed params for one file into its HDF header (CSV is the gold standard)."""
  hdf5_path = _resolve_data_file(req.filename)
  timestamp = _timestamp_from_filename(req.filename)
  row = _lookup_csv_row(timestamp)
  if row is None:
    raise HTTPException(
      status_code=404,
      detail=f"No committed CSV row for {timestamp}. Commit first.",
    )
  try:
    px0, py0, px1, py1 = (float(row[k]) for k in ("px0", "py0", "px1", "py1"))
  except (KeyError, TypeError, ValueError):
    raise HTTPException(status_code=500, detail=f"Stored CSV row for {timestamp} has non-numeric params.")
  _write_params_to_header(hdf5_path, px0, py0, px1, py1)
  return {"ok": True, "time": timestamp}


@app.post("/api/update-all-headers")
def update_all_headers() -> Dict[str, Any]:
  """Write every CSV-committed row into its matching file header."""
  rows = _valid_csv_rows()
  table = {r["Time"]: r for r in rows}
  if not DATA_DIR.is_dir():
    return {"updated": [], "skipped": []}
  exts = {".hdf", ".hdf5", ".h5"}
  updated: List[str] = []
  skipped: List[str] = []
  for path in sorted(p for p in DATA_DIR.iterdir() if p.is_file() and p.suffix in exts):
    timestamp: str | None = None
    try:
      meta = recover_fits_from_h5(str(path), return_meta_only=True)
      if isinstance(meta, dict):
        timestamp = _time_from_header_meta(meta)
    except Exception:
      traceback.print_exc()
    if timestamp is None:
      timestamp = _time_from_filename_only(path.name)
    row = table.get(_csv_time({"Time": timestamp or ""}) or "")
    if row is None:
      skipped.append(path.name)
      continue
    try:
      px0, py0, px1, py1 = (float(row[k]) for k in ("px0", "py0", "px1", "py1"))
    except (KeyError, TypeError, ValueError):
      skipped.append(path.name)
      continue
    _write_params_to_header(path, px0, py0, px1, py1)
    updated.append(path.name)
  return {"updated": updated, "skipped": skipped}


@app.get("/api/browse")
def browse(path: str = Query("")) -> Dict[str, Any]:
  """List subdirectories and CSV files under a server-side directory."""
  if path:
    target = Path(path).expanduser()
  else:
    try:
      default = _resolve_outfile(OUTFILE_PATH).parent
    except Exception:
      default = Path.home()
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


def _nan_to_none(v: Any) -> float | None:
  try:
    if v is None or (isinstance(v, float) and np.isnan(v)):
      return None
    return float(v)
  except (TypeError, ValueError):
    return None


@app.post("/api/uncommit")
def uncommit(req: UpdateHeaderRequest) -> Dict[str, Any]:
  """Remove the committed CSV row for one file (un-commit)."""
  timestamp = _timestamp_from_filename(req.filename)
  target = _csv_time({"Time": timestamp}) or _normalize_time(timestamp)
  outfile = _resolve_outfile(OUTFILE_PATH)
  if not outfile.exists():
    raise HTTPException(status_code=404, detail=f"No committed row for {timestamp}.")
  with outfile.open("r", newline="") as f:
    reader = csv.DictReader(f)
    fieldnames = list(reader.fieldnames or ["Time", "px0", "px1", "py0", "py1"])
    rows = list(reader)
  kept = [r for r in rows if _csv_time(r) != target]
  if len(kept) == len(rows):
    raise HTTPException(status_code=404, detail=f"No committed row for {timestamp}.")
  with outfile.open("w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(kept)
  return {"ok": True, "time": timestamp}


@app.post("/api/auto-fit")
def auto_fit_file(req: UpdateHeaderRequest) -> Dict[str, Any]:
  """Fit refraction params automatically (quiet-Sun center-of-mass vs 1/f^2)."""
  hdf5_path = _resolve_data_file(req.filename)
  try:
    meta, data = recover_fits_from_h5(str(hdf5_path), return_data=True)
    if not isinstance(meta, dict):
      raise ValueError("No metadata recovered from file")
    record = refraction_fit_param(data=data, meta=meta)
  except Exception as exc:
    traceback.print_exc()
    raise HTTPException(status_code=500, detail=f"Auto fit failed: {exc}") from exc
  return {
    "px0": _nan_to_none(record.get("px0")),
    "py0": _nan_to_none(record.get("py0")),
    "px1": _nan_to_none(record.get("px1")),
    "py1": _nan_to_none(record.get("py1")),
    "nUsed": int(record.get("n_used", 0)),
    "nRequired": int(record.get("n_required", 0)),
  }


@app.get("/api/contours")
def get_contours(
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
  requested = Path(filename)
  if requested.is_absolute() or ".." in requested.parts:
    raise HTTPException(status_code=400, detail=f"Invalid filename: {filename}")
  hdf5_path = (DATA_DIR / requested).resolve()
  try:
    inside = hdf5_path.is_relative_to(DATA_DIR.resolve())
  except AttributeError:  # Python < 3.9
    inside = str(hdf5_path).startswith(str(DATA_DIR.resolve()))
  if not inside or not hdf5_path.is_file():
    raise HTTPException(status_code=404, detail=f"HDF5 file not found: {filename}")

  channel_indices: List[int] | None = None
  if channels is not None:
    try:
      channel_indices = [int(part) for part in channels.split(",") if part.strip() != ""]
    except ValueError as exc:
      raise HTTPException(status_code=400, detail=f"Invalid channels list: {channels}") from exc

  try:
    freqs_hz, data, x_coords, y_coords = _load_image_cube_from_hdf5(hdf5_path)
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
  except Exception as exc:  # pragma: no cover - error path
    # Log full traceback to help with debugging in development.
    traceback.print_exc()
    raise HTTPException(status_code=500, detail=str(exc)) from exc

  return payload


@app.get("/api/channel-list")
def get_channel_list(
    filename: str = Query(..., description="HDF5 file name under the data/ directory"),
) -> Dict[str, Any]:
  """Return channel metadata and SNR without computing contours."""
  requested = Path(filename)
  if requested.is_absolute() or ".." in requested.parts:
    raise HTTPException(status_code=400, detail=f"Invalid filename: {filename}")
  hdf5_path = (DATA_DIR / requested).resolve()
  try:
    inside = hdf5_path.is_relative_to(DATA_DIR.resolve())
  except AttributeError:  # Python < 3.9
    inside = str(hdf5_path).startswith(str(DATA_DIR.resolve()))
  if not inside or not hdf5_path.is_file():
    raise HTTPException(status_code=404, detail=f"HDF5 file not found: {filename}")

  try:
    freqs_hz, data, _x_coords, _y_coords = _load_image_cube_from_hdf5(hdf5_path)
  except Exception as exc:
    traceback.print_exc()
    raise HTTPException(status_code=500, detail=str(exc)) from exc

  channels: List[Dict[str, Any]] = []
  for ch_idx, freq_hz in enumerate(np.asarray(freqs_hz, dtype=float).reshape(-1)):
    channels.append(
      {
        "id": f"ch{ch_idx:04d}",
        "index": ch_idx,
        "freqHz": float(freq_hz),
        "snr": _channel_snr(data[ch_idx]),
      }
    )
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

