"""Make a provisional OVRO-LWA correction table from a series of Level 1 Stokes I images.

With --anchors only supplied labels set the absolute alignment. Otherwise
look for extended quiet disks. Missing estimates stay out of the CSV.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from astropy.io import fits

if __package__:
    from . import anchor_pilot as pilot
else:
    import anchor_pilot as pilot
from corrections import CorrectionTable, normalize_time
from util import recover_fits_from_h5

F0 = pilot.F0
MAX_SPAN = 1200  # seconds between bounding anchors
CAPS = (1.5e5, 4e5)
NAMES = ("px0", "py0", "px1", "py1")


def unpack(row):
    """Rows of the result are A (50 MHz dispersive term) and B, both in arcsec."""
    return np.array([float(row[k]) for k in NAMES]).reshape(2, 2) / [[F0**2], [1]]


def pack(time, ab):
    return {"Time": time, **dict(zip(NAMES, (ab * [[F0**2], [1]]).ravel()))}


def read(path, header_only=False):
    """Use original WCS, including CRVAL, even for nominally Sun-centered images."""
    if ".lev1_" not in path.name:
        raise ValueError(f"Expected Level 1 input: {path}")
    if path.suffix == ".hdf" and path.name.endswith("image_I.hdf"):
        if header_only:
            return recover_fits_from_h5(path, return_meta_only=True)["header"]
        meta, cube = recover_fits_from_h5(path, return_data=True)
        h, hz = meta["header"], meta["cfreqs"]
    elif path.suffix == ".fits":
        with fits.open(path) as hdus:
            h = hdus[0].header
            if h.get("CTYPE4") != "STOKES" or h.get("CRVAL4") != 1 or h.get("NAXIS4") != 1:
                raise ValueError(f"Expected single Stokes I: {path}")
            if header_only:
                return h
            hz, cube = hdus[1].data["cfreqs"].copy(), hdus[0].data.copy()
    else:
        raise ValueError(f"Expected Stokes I HDF or FITS: {path}")
    if (h.get("BUNIT") != "K" or any(h.get("CUNIT"+i) != "arcsec" for i in "12")
            or any(h.get(k, 0) for k in ("PC1_2", "PC2_1", "PC01_2", "PC02_1", "CD1_2", "CD2_1"))
            or any(h.get(k, 1) != 1 for k in ("PC1_1", "PC2_2", "PC01_1", "PC02_2"))):
        raise ValueError(f"Expected axis-aligned sky coordinates in arcsec and brightness in K: {path}")
    if cube.shape[:2] != (1, len(hz)) or cube.ndim != 4 or not np.all(np.diff(hz) > 0):
        raise ValueError(f"Invalid Stokes I cube or frequency axis: {path}")
    scale = np.array([h["CDELT1"], h["CDELT2"]])
    origin = np.array([h["CRVAL1"], h["CRVAL2"]]) + (1 - np.array([h["CRPIX1"], h["CRPIX2"]])) * scale
    return h, np.asarray(hz, dtype=float), cube[0], scale, origin


def bands(hz):
    # Limit the influence of adjacent fine channels. Select an actual channel
    # near each OVRO-LWA band center, with a deterministic tie break.
    if len(hz) > 24:
        targets = (34.05835 + 4.59375 * np.arange(12)) * 1e6
        idx = np.abs(hz[:, None] - targets).argmin(axis=0)
        return idx[np.abs(hz[idx] - targets) < .5e6]
    return np.flatnonzero((hz > 30e6) & (hz < 86e6))


@dataclass
class Image:
    hz: np.ndarray
    data: np.ndarray
    scale: np.ndarray
    origin: np.ndarray


def outliers(data):
    """Flag extreme scale failures relative to this cube, before clipping."""
    amplitude = np.fmax(np.fmax.reduce(data, axis=(1, 2)), -np.fmin.reduce(data, axis=(1, 2)))
    positive = amplitude[np.isfinite(amplitude) & (amplitude > 0)]
    bad = ~np.isfinite(amplitude) | (amplitude <= 0)
    if len(positive) >= 5:
        bad |= amplitude > 1e5 * np.median(positive)
    return bad


def load_image(path):
    _, hz, cube, scale, origin = read(path)
    sel = bands(hz)
    samples = cube[sel].astype("f4")
    samples[outliers(cube)[sel]] = np.nan
    return Image(hz[sel], samples, scale, origin)


load = lru_cache(maxsize=4)(load_image)


def disk(im):
    """Keep the original geometric tests, using all sampled independent bands."""
    fit = pilot.spatial_candidate(im.data, im.hz, im.scale, im.origin)
    return np.stack([fit.a, fit.b]) if fit else None


@dataclass
class Estimate:
    ab: np.ndarray | None
    status: str
    channels: int = 0
    weight: float = 0.
    departure: float = np.nan
    scatter: float = np.nan
    closure: float = np.nan
    split: float = np.nan
    original: dict | None = None

    def csv_row(self, time):
        # A round trip through 50 MHz units can change the last significant digit.
        if self.original is not None:
            return {"Time": time, **{k: self.original[k] for k in NAMES}}
        return pack(time, self.ab)


def refine(left, right, w, q, first, second, pixel):
    """Remove the linear trend *per channel* before combining time differences.

    first and second are (n_band, n_brightness_caps, xy) apparent shifts
    left -> target and target -> right. A linear drift in each channel's own
    source position cancels exactly, even with irregular sampling.
    """
    linear = (1 - w)*left + w*right
    q = np.asarray(q)
    if len(q) < 5 or np.ptp(q) < .45:
        return Estimate(linear, "linear_support", len(q))
    q3 = q[:, None, None]
    d = ((1 - w)*first - w*second) / q3
    by_cap = np.median(d, axis=0)
    delta = by_cap.mean(axis=0)
    amplitude = pilot.norm(delta)
    scatter = np.median(pilot.norm(d - delta))
    # Check measured displacement between endpoints against both known terms.
    da, db = right - left
    mismatch = (first + second - db)/q3 - da
    closure = pilot.norm(np.median(mismatch, axis=(0, 1)))
    order = np.argsort(q)
    half = len(q)//2
    split = pilot.norm(np.median(d[order[:half]], axis=(0, 1))
                       - np.median(d[order[-half:]], axis=(0, 1)))
    floor = max(pixel, scatter, pilot.norm(by_cap[0] - by_cap[1]), closure, split)
    weight = 1 - (floor/amplitude)**2 if amplitude > floor else 0.
    linear[0] += weight * delta
    return Estimate(linear, "tracked" if weight else "linear_disagreement", len(q),
                    weight, amplitude, scatter, closure, split)


def between(images, left, right, w):
    """Register matching physical frequencies only, including partial band grids."""
    if not 0 < w < 1:
        raise ValueError("The target must be strictly between its anchors")
    start, mid, end = images
    if any(im.data.shape[1:] != mid.data.shape[1:] or not np.allclose(im.scale, mid.scale)
           for im in (start, end)):
        return Estimate((1-w)*left + w*right, "linear_grid")
    q, shifts = [], []
    for hz in mid.hz:
        idx = [int(np.argmin(abs(im.hz - hz))) if len(im.hz) else None for im in images]
        if any(k is None or abs(im.hz[k] - hz) > 1e3 for im, k in zip(images, idx)):
            continue
        pairs = []
        for cap in CAPS:
            a, b, c = [pilot.prepare(im.data[k], cap) for im, k in zip(images, idx)]
            u = pilot.measure(b, a, mid.scale, mid.origin - start.origin, max_error=.7)
            v = pilot.measure(c, b, mid.scale, end.origin - mid.origin, max_error=.7)
            if u is None or v is None:
                break
            pairs.append([u, v])
        if len(pairs) == len(CAPS):
            shifts.append(pairs)
            q.append((F0/hz)**2)
    if not shifts:
        return Estimate((1-w)*left + w*right, "linear_support")
    first, second = np.moveaxis(np.array(shifts), 2, 0)
    return refine(left, right, w, q, first, second, np.max(np.abs(mid.scale)))


def estimate(paths, anchors=None, max_span=MAX_SPAN, max_gap=None):
    """Never extrapolate. In dense series, also reject brackets crossing outages."""
    obs = sorted((normalize_time(read(p, True)["DATE-OBS"]), p) for p in paths)
    manual = CorrectionTable(anchors, [t for t, _ in obs]).rows if anchors is not None else None
    for time, result in steps(obs, manual, max_span, max_gap, load):
        if result is not None:
            yield time, result


def steps(obs, manual, max_span, max_gap, loader):
    """Process sorted (UTC, path) pairs. A None result reports disk-scan progress."""
    times = [t for t, _ in obs]
    if not times or None in times or len(times) != len(set(times)):
        raise ValueError("Expected distinct observation times for one Stokes I product")
    seconds = np.array([(datetime.fromisoformat(t) - datetime.fromisoformat(times[0])).total_seconds()
                        for t in times])
    if max_gap is None:
        # A sparse selection of labeled files is not a continuous 10 s series.
        # For dense inputs use the pilot's continuity limit unless overridden.
        dense = len(times) >= 10 and np.median(np.diff(seconds)) <= 30.5
        max_gap = pilot.MAX_GAP if dense else max_span
    fixed = {}
    for i, (time, path) in enumerate(obs):
        if manual is None:
            ab = disk(loader(path))
            if ab is not None:
                fixed[i] = ab
            yield time, None
        elif time in manual:
            fixed[i] = unpack(manual[time])
    if manual is not None and not fixed:
        raise ValueError("No supplied anchor matched an input timestamp")
    ids = sorted(fixed)
    for i, (time, path) in enumerate(obs):
        if i in fixed:
            result = (Estimate(fixed[i], "manual", original=manual[time]) if manual is not None
                      else Estimate(fixed[i], "disk"))
        else:
            k = np.searchsorted(ids, i)
            result = Estimate(None, "unbracketed")
            if 0 < k < len(ids):
                a, b = ids[k-1], ids[k]
                span = seconds[b] - seconds[a]
                if span > max_span or np.max(np.diff(seconds[a:b+1])) > max_gap:
                    result = Estimate(None, "gap")
                else:
                    w = (seconds[i] - seconds[a])/span
                    result = between([loader(obs[j][1]) for j in (a, i, b)], fixed[a], fixed[b], w)
        yield time, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--anchors", type=Path, help="Optional manual CSV covering some input frames")
    parser.add_argument("--max-span", type=float, default=MAX_SPAN, help="Maximum bracket duration in seconds")
    parser.add_argument("--max-gap", type=float, help="Maximum gap between adjacent input frames, seconds "
                        "(default 60 for dense runs of >=10 frames, otherwise --max-span)")
    parser.add_argument("--output", type=Path, required=True, help="New proposal CSV and sibling .quality.tsv")
    args = parser.parse_args()
    out = args.output
    quality = out.with_suffix(".quality.tsv")
    if out.suffix != ".csv" or out.exists() or quality.exists():
        parser.error("Use a new CSV path to protect existing tables")
    if args.anchors and not args.anchors.is_file():
        parser.error("Missing manual CSV")
    if any(x is not None and (not np.isfinite(x) or x <= 0) for x in (args.max_span, args.max_gap)):
        parser.error("Expected positive maximum span and gap")
    rows = list(estimate(args.files, args.anchors, args.max_span, args.max_gap))
    out.parent.mkdir(exist_ok=True, parents=True)
    with out.open("x", newline="") as table, quality.open("x", newline="") as log:
        writer = csv.DictWriter(table, fieldnames=["Time", "px0", "px1", "py0", "py1"])
        writer.writeheader()
        fields = ["status", "channels", "weight", "departure", "scatter", "closure", "split"]
        diag = csv.writer(log, delimiter="\t")
        diag.writerow(["Time", *fields])
        for time, result in rows:
            if result.ab is not None:
                writer.writerow(result.csv_row(time))
            diag.writerow([time, *[getattr(result, key) for key in fields]])
    print(f"{sum(x.ab is not None for _, x in rows)} of {len(rows)} frames with estimates. Review {quality}")


if __name__ == "__main__":
    main()
