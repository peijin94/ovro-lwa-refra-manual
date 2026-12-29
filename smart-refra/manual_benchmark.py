"""Audit the external manual ZIP against original Stokes I and score bracketed predictions.

Run from the repository root. Only the user-supplied ZIP and local science
files are read. Downloaded data and all reports live in ignored directories.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from datetime import datetime
import io
from pathlib import Path
import warnings
from zipfile import ZipFile

from astropy.io.fits.verify import VerifyWarning
import numpy as np

import track
from anchor_pilot import norm
from corrections import normalize_time

OUT = Path(__file__).resolve().parent / "results/external"
FREQ = (40, 50, 80)


def write(path, records):
    if not records:
        raise ValueError(f"No rows for {path}")
    with path.open("w", newline="") as fp:
        w = csv.DictWriter(fp, list(records[0]), delimiter="\t")
        w.writeheader()
        w.writerows(records)


def labels(archive):
    rows = {}
    with ZipFile(archive) as z:
        for item in z.infolist():
            p = Path(item.filename)
            if p.suffix != ".csv" or "__MACOSX" in p.parts or p.name.startswith("._"):
                continue
            with z.open(item) as stream:
                for r in csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig")):
                    t = normalize_time(r["time"])
                    if t is None or t in rows or not np.isfinite(track.unpack(r)).all():
                        raise ValueError(f"Bad or duplicate label in {p.name}: {r}")
                    rows[t] = (p.name, track.unpack(r))
    return dict(sorted(rows.items()))


def inspect_file(path):
    warnings.filterwarnings("ignore", category=VerifyWarning)
    h, hz, data, scale, _ = track.read(path)
    finite = np.isfinite(data)
    valid = finite.any(axis=(1, 2))
    bad = track.outliers(data)
    fmt = lambda mask: ",".join(f"{x/1e6:.6f}" for x in hz[mask])
    peak = np.fmax.reduce(data, axis=(1, 2))
    trough = np.fmin.reduce(data, axis=(1, 2))
    review = (peak > 100*np.nanmedian(peak)) & (trough < -.2*peak) & ~bad
    return dict(path=str(path), utc=normalize_time(h["DATE-OBS"]),
                product="mfs" if "_mfs_" in path.name else "fch",
                planes=len(hz), valid=int(valid.sum()), finite_fraction=finite.mean(),
                min_MHz=hz.min()/1e6, max_MHz=hz.max()/1e6, pixel_arcsec=scale[0],
                peak_MK=np.nanmax(data)/1e6, excluded_MHz=fmt(bad), review_MHz=fmt(review))


def offsets(ab):
    return np.array([[(50/f)**2, 1] for f in FREQ]) @ ab


def inventory(root, out):
    paths = sorted(p for p in root.rglob("*.lev1_*") if p.name.endswith(("_I.hdf", ".image.fits"))
                   and not p.name.startswith("."))
    with ProcessPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(inspect_file, paths))
    write(out / "files.tsv", records)
    for kind in ("mfs", "fch"):
        subset = [r for r in records if r["product"] == kind]
        print(kind, len(subset), "files,", sum(r["valid"] for r in subset), "valid planes of",
              sum(r["planes"] for r in subset))


def image_index(paths):
    index = {}
    for p in sorted(paths):
        utc = normalize_time(track.read(p, True)["DATE-OBS"])
        t = utc[:19]
        if t in index:
            raise ValueError(f"Ambiguous whole second {t}")
        index[t] = (datetime.fromisoformat(utc), p)
    return index


def match(rows, index, out):
    table, matched = [], []
    for time, (source, ab) in rows.items():
        key = time[:19]
        stamp = datetime.fromisoformat(time)
        epoch, path = index.get(key) or min(index.values(), key=lambda x: abs(x[0] - stamp))
        delta = (epoch - stamp).total_seconds()
        status = "matched" if key in index else "nearest_only"
        if status == "matched":
            matched.append((source, epoch, ab, path))
        row = dict(source=source, time=time, status=status, closest=epoch.isoformat(), delta_s=delta,
                   file=path.name, ax50=ab[0, 0], ay50=ab[0, 1], bx=ab[1, 0], by=ab[1, 1])
        for f, (x, y) in zip(FREQ, offsets(ab)):
            row.update({f"x{f}": x, f"y{f}": y, f"r{f}": np.hypot(x, y)})
        table.append(row)
    write(out / "shifts.tsv", table)
    print(Counter(r["status"] for r in table))
    return matched


def automatic(matched, out):
    """No input correction is used to estimate positions in this test."""
    estimates = dict(track.estimate([p for _, _, _, p in matched]))
    with (out / "automatic-proposals.csv").open("w", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=["Time", "px0", "px1", "py0", "py1"])
        writer.writeheader()
        writer.writerows(track.pack(t, e.ab) for t, e in estimates.items() if e.ab is not None)
    table = []
    for _, t, truth, p in matched:
        key = normalize_time(t.isoformat())
        im = track.load(p)
        idx = np.flatnonzero(im.hz > 33e6)[::2]
        before = track.pilot.spatial_candidate(im.data[idx], im.hz[idx], im.scale, im.origin)
        result = estimates[key]
        row = dict(utc=key, status=result.status, peak_MK=np.nanmax(im.data)/1e6)
        for label, v in (("pilot", np.stack([before.a, before.b]) if before else None),
                         ("auto", result.ab)):
            diff = norm(offsets(v-truth)) if v is not None else [np.nan]*len(FREQ)
            row.update({f"{label}_{f}": e for f, e in zip(FREQ, diff)})
        table.append(row)
    write(out / "automatic.tsv", table)
    print("Auto", Counter(x["status"] for x in table))


def windows(series, count):
    for i in range(len(series)-count-1):
        block = series[i:i+count+2]
        if len({x[0] for x in block}) > 1:
            continue
        for target in block[1:-1]:
            yield block[0], target, block[-1]


def trials(series, sequence=None, count=1):
    """Hide a block of labels. Only the two bounding labels inform a prediction."""
    records = []
    for left, target, right in windows(series, count):
        span = (right[1] - left[1]).total_seconds()
        if not 0 < span <= track.MAX_SPAN:
            continue
        w = (target[1] - left[1]).total_seconds() / span
        baseline = (1 - w)*left[2] + w*right[2]
        result = track.between([track.load(x[3]) for x in (left, target, right)], left[2], right[2], w)
        row = dict(source=target[0], left=left[1].isoformat(), utc=target[1].isoformat(),
                   right=right[1].isoformat(), span=span, status=result.status, n=result.channels,
                   weight=result.weight, departure=result.departure, scatter=result.scatter,
                   closure=result.closure, split=result.split)
        if sequence is not None:
            ts = [t for t in sequence if left[1] <= t <= right[1]]
            row["max_gap_s"] = max((b-a).total_seconds() for a, b in zip(ts, ts[1:]))
        for label, ab in (("manual", target[2]), ("linear", baseline), ("new", result.ab)):
            for f, xy in zip(FREQ, offsets(ab)):
                row.update({f"{label}_x{f}": xy[0], f"{label}_y{f}": xy[1]})
            if label != "manual":
                row.update({f"{label}_{f}": e for f, e in zip(FREQ, norm(offsets(ab-target[2])))})
        records.append(row)
    return records


def summary(name, table):
    if not table:
        return
    diff = np.array([[[r[f"{key}_{f}"] for f in FREQ] for key in ("linear", "new")] for r in table])
    delta = diff[:, 1, 1] - diff[:, 0, 1]
    print(name, "N", len(table), "changes", np.count_nonzero(delta), "worse", np.sum(delta > 0),
          "median linear / new at", FREQ, np.median(diff, axis=0).round(1).ravel())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("data", type=Path)
    parser.add_argument("--foxsi", type=Path)
    parser.add_argument("--inventory", action="store_true", help="Decode every MFS and FCH plane")
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    index = image_index(p for p in args.data.rglob("*.lev1_mfs_*")
                        if p.name.endswith(("_I.hdf", ".image.fits")) and not p.name.startswith("."))
    series = match(labels(args.zip), index, out)
    records = trials(series)
    write(out / "withheld.tsv", records)
    summary("All", records)
    summary("Development", [r for r in records if r["utc"] < "2024-07"])
    summary("Later observations", [r for r in records if r["utc"] >= "2024-07"])
    blocks = trials(series, count=2)
    write(out / "withheld-pairs.tsv", blocks)
    summary("Two successive labels", blocks)
    if args.foxsi:
        files = image_index((args.foxsi / "hdf/mfs-I").glob("*.lev1_mfs_*_I.hdf"))
        with (args.foxsi / "release-20260514/manual_corr.csv").open() as stream:
            fox = [("May14", files[r["Time"][:19]][0], track.unpack(r), files[r["Time"][:19]][1])
                   for r in csv.DictReader(stream)]
        test = trials(fox, sorted(t for t, p in files.values()))
        write(out / "may14.tsv", test)
        summary("May 14", test)
        summary("May 14, continuous runs", [r for r in test if r["max_gap_s"] <= 60])
    automatic(series, out)
    if args.inventory:
        inventory(args.data, out)


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=VerifyWarning)
    main()
