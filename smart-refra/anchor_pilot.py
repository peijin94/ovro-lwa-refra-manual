"""Explore disk references and same-frequency time registration on short Level 1 windows.

Diagnostic only. All shifts are apparent motion in arcsec, positive along the
WCS axes. No image resampling, archive writes or changes to the manual table.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path
import sys

import numpy as np
from scipy import ndimage as ndi
from scipy.signal.windows import tukey
from skimage.registration import phase_cross_correlation

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from corrections import CorrectionTable, normalize_time
from util import recover_fits_from_h5

F0 = 50e6
MAX_GAP = 60.0
MAX_LINK = 180.0


def norm(v):
    return np.linalg.norm(v, axis=-1)


def sample(paths):
    """Decode the project HDF format. Keep actual channel frequencies, in Hz."""
    rows = []
    for path in paths:
        if not path.name.endswith('image_I.hdf') or '.lev1_' not in path.name:
            raise ValueError(f'Expected original Level 1 Stokes I: {path}')
        meta, cube = recover_fits_from_h5(path, return_data=True)
        h = meta['header']
        if h['BUNIT'] != 'K' or any(h[f'CUNIT{i}'] != 'arcsec' for i in (1, 2)):
            raise ValueError('Expected brightness in K and sky coordinates in arcsec')
        if any(h.get(key, 0) for key in ('PC1_2', 'PC2_1', 'PC01_2', 'PC02_1')):
            raise ValueError('This pilot requires an axis-aligned grid')
        hz = np.asarray(meta['cfreqs'], dtype=float)
        if '_fch_' in path.name:
            target = np.arange(36, 85, 4) * 1e6
            sel = np.abs(hz[:, None] - target).argmin(axis=0)
            if np.max(abs(hz[sel] - target)) > 0.25e6:
                raise ValueError(f'Missing pilot frequencies in {path}')
        elif '_mfs_' in path.name:
            sel = np.flatnonzero((hz > 33e6) & (hz < 86e6))
        else:
            raise ValueError(f'Unknown product: {path}')
        scale = np.array([h['CDELT1'], h['CDELT2']])
        origin = np.array([h['CRVAL1'], h['CRVAL2']]) + (1 - np.array([h['CRPIX1'], h['CRPIX2']])) * scale
        rows.append(dict(images=cube[0, sel].astype('f4'), times=h['DATE-OBS'],
                         hz=hz[sel], scale=scale, origin=origin))
    if not rows:
        raise ValueError('No HDF files supplied')
    rows.sort(key=lambda row: row['times'])
    return {key: np.stack([row[key] for row in rows]) for key in rows[0]}


def segments(data):
    times = data['times'].astype('datetime64[us]')
    seconds = (times - times[0]) / np.timedelta64(1, 's')
    if not np.isfinite(seconds).all() or (np.diff(seconds) <= 0).any():
        raise ValueError('Frames must have distinct, increasing UTC times')
    for ix in np.split(np.arange(len(times)), np.flatnonzero(np.diff(seconds) > MAX_GAP) + 1):
        hz, scale = data['hz'][ix], data['scale'][ix]
        if (hz.shape[1] < 7 or not np.allclose(hz, hz[0], rtol=0, atol=1000)
                or not np.allclose(scale, scale[0]) or np.any(scale == 0)
                or not np.all(np.diff(hz[0]) > 0)):
            raise ValueError('Use matching channel grids and pixel scales per segment')
        yield ix, seconds[ix] - seconds[ix[0]]


def prepare(img, cap=4e5):
    valid = np.isfinite(img)
    if not valid.any():
        return None
    a = np.where(valid, img - np.median(img[valid]), 0).clip(0, cap)
    if not np.any(a):
        return None
    window = np.outer(tukey(a.shape[0], .25), tukey(a.shape[1], .25))
    return np.fft.fft2(a * window)


def measure(later, earlier, scale, origin_delta, max_error=.6):
    if earlier is None or later is None:
        return None
    shift, error, _ = phase_cross_correlation(
        later, earlier, space='fourier', normalization=None, upsample_factor=20)
    if not np.isfinite(error) or error > max_error or np.any(abs(shift) >= np.array(later.shape) / 4):
        return None
    return shift[::-1] * scale + origin_delta


@dataclass
class Link:
    i: int
    j: int
    delta: np.ndarray
    scatter: float


def links(images, hz, origins, scale, seconds):
    """Use alternating channels for tracking. Others only measure prediction error."""
    spectra = [[prepare(img) for img in row] for row in images]
    q = (F0 / hz) ** 2
    train, test = [], {}
    for i in range(len(seconds)):
        for j in range(i + 1, len(seconds)):
            short = seconds[j] - seconds[i] <= MAX_LINK
            if not short and i != 0:
                break
            obs = []
            for k in range(len(hz)):
                if not short and k % 2 == 0:
                    continue
                xy = measure(spectra[j][k], spectra[i][k], scale, origins[j] - origins[i])
                if xy is not None:
                    obs.append((k, xy))
            shifts = np.array([xy / q[k] for k, xy in obs if k % 2 == 0])
            if len(shifts) >= 4:
                delta = np.median(shifts, axis=0)
                train.append(Link(i, j, delta, np.median(norm(shifts - delta))))
            other = [(q[k], xy) for k, xy in obs if k % 2 == 1]
            if len(other) >= 3:
                factors, values = zip(*other)
                test[i, j] = np.array(factors)[:, None], np.stack(values)
    return train, test


def solve(n, edges, omit=None):
    """Robust differences on each connected component, with a separate zero per component."""
    edges = [e for e in edges if omit not in (e.i, e.j)]
    labels = np.arange(n)
    for e in edges:
        a, b = labels[e.i], labels[e.j]
        labels[labels == max(a, b)] = min(a, b)
    rel = np.zeros((n, 2))
    if not edges:
        return rel, labels
    free = labels != np.arange(n)
    mat = np.zeros((len(edges), n))
    for row, e in enumerate(edges):
        mat[row, e.i], mat[row, e.j] = -1, 1
    mat = mat[:, free]
    obs = np.array([e.delta for e in edges])
    scale = np.maximum(45., [e.scatter for e in edges])
    weights = 1 / scale
    for _ in range(10):
        w = weights[:, None]
        rel[free] = np.linalg.lstsq(mat * w, obs * w, rcond=None)[0]
        residual = norm(mat @ rel[free] - obs) / scale
        weights = 1 / (scale * np.sqrt(np.maximum(1., residual / 1.5)))
    return rel, labels


def errors(seconds, edges, test, rel, labels):
    """Test unseen bands from frame zero, and interpolation with one epoch removed."""
    n = len(seconds)
    chain = np.full_like(rel, np.nan)
    chain[0] = 0
    adjacent = {e.j: e.delta for e in edges if e.j == e.i + 1}
    result = np.full((n, 5), np.nan)
    for j in range(1, n):
        if j in adjacent:
            chain[j] = chain[j - 1] + adjacent[j]
        if (0, j) in test and labels[j] == 0:
            q, xy = test[0, j]
            result[j, :3] = [np.median(norm(xy - q * d)) for d in (0, chain[j], rel[j])]
        if j + 1 == n or (j - 1, j) not in test:
            continue
        # This fit sees no image measurements involving the target time.
        without, ids = solve(n, edges, omit=j)
        if ids[j - 1] != ids[j + 1]:
            continue
        frac = (seconds[j] - seconds[j - 1]) / (seconds[j + 1] - seconds[j - 1])
        predicted = frac * (without[j + 1] - without[j - 1])
        q, xy = test[j - 1, j]
        result[j, 3:] = [np.median(norm(xy)), np.median(norm(xy - q * predicted))]
    return result


def limb_center(image, level, scale):
    """Center from opposite boundary arcs, with one vote per direction."""
    labels, count = ndi.label(image >= level)
    if not count:
        return None
    disk = labels == np.argmax(np.bincount(labels.ravel())[1:]) + 1
    if disk[[0, -1]].any() or disk[:, [0, -1]].any():
        return None
    disk = ndi.binary_fill_holes(disk)
    area = disk.sum() * abs(np.prod(scale))
    if not 850 < np.sqrt(area / np.pi) < 3200:
        return None
    edge = np.argwhere(disk & ~ndi.binary_erosion(disk))[:, ::-1] * scale
    center = np.median(edge, axis=0)
    # Sixteen diameters. An asymmetric extension only affects its own sectors.
    angles = np.arange(16) * np.pi / 16
    directions = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    for _ in range(4):
        xy = edge - center
        sectors = np.rint(np.arctan2(xy[:, 1], xy[:, 0]) * 16 / np.pi).astype(int) % 32
        radius = norm(xy)
        radii = np.array([np.median(radius[sectors == i]) if i in sectors else np.nan
                          for i in range(32)])
        midpoints = (radii[:16] - radii[16:]) / 2
        good = np.isfinite(midpoints)
        if good.sum() < 12:
            return None
        d, m = directions[good], midpoints[good]
        weights = np.sqrt(np.minimum(1., 90 / np.maximum(abs(m), 1.)))
        step = np.linalg.lstsq(d * weights[:, None], m * weights, rcond=None)[0]
        center += step
    return center, np.percentile(abs(m - d @ step), 80)


@dataclass
class Candidate:
    a: np.ndarray
    b: np.ndarray
    score: float
    channels: int


def spatial_candidate(images, hz, scale, origin):
    """Heuristic, provisional disk fit. Lower score means more consistent geometry."""
    centers, spread, factors = [], [], []
    for img, f in zip(images, hz):
        if f < 43e6 or not np.isfinite(img).any() or np.nanmax(img) > 2e6:
            continue
        fits = [limb_center(img, level, scale) for level in (120000, 180000, 240000)]
        if any(fit is None for fit in fits):
            continue
        points, residuals = zip(*fits)
        center = np.median(points, axis=0)
        instability = max(max(residuals), norm(np.asarray(points) - center).max())
        if instability > 180:
            continue
        centers.append(center + origin)
        spread.append(instability)
        factors.append((F0 / f) ** 2)
    if len(centers) < 4 or np.ptp(factors) < .4:
        return None
    design = np.column_stack([factors, np.ones(len(factors))])
    a, b = np.linalg.lstsq(design, centers, rcond=None)[0]
    residual = norm(design @ np.stack([a, b]) - centers)
    if np.max(residual) > 180:
        return None
    score = np.hypot(np.median(spread), np.median(residual)) / np.ptp(factors)
    return Candidate(a, b, score, len(centers))


def analyze(data):
    for ix, seconds in segments(data):
        hz = data['hz'][ix[0]]
        images, origins, scale = data['images'][ix], data['origin'][ix], data['scale'][ix[0]]
        edges, test = links(images, hz, origins, scale, seconds)
        rel, labels = solve(len(ix), edges)
        err = errors(seconds, edges, test, rel, labels)
        candidates = [spatial_candidate(im[::2], hz[::2], scale, org)
                      for im, org in zip(images, origins)]
        for label in np.unique(labels):
            group = np.flatnonzero(labels == label)
            good = [i for i in group if candidates[i] is not None]
            # Transport each disk fit to the component's common time origin.
            # Compare complete offsets, since slope and intercept can covary.
            q = (F0 / np.array([50e6, 80e6]))[:, None] ** 2
            predictions = {i: q * (candidates[i].a - rel[i]) + candidates[i].b for i in good}

            def rank(i):
                mismatch = [norm(rel[e.j] - rel[e.i] - e.delta) + e.scatter
                            for e in edges if i in (e.i, e.j)]
                others = [norm(predictions[i] - predictions[j]) for j in good if j != i]
                disagreement = np.median(others) if others else 0.
                return candidates[i].score + np.median(mismatch) + disagreement

            anchor = min(good, key=rank) if good and len(group) > 1 else None
            ref = anchor if anchor is not None else label
            for i in group:
                yield (ix[i], ix[ref], anchor is not None, candidates[i], rel[i] - rel[ref],
                       err[i], sum(i in (e.i, e.j) for e in edges))


def bracket(rows, times):
    """Fill only an isolated epoch between two measured neighbors in the same component."""
    rows = sorted(rows, key=lambda row: row[0])
    seconds = (times.astype('datetime64[us]') - np.datetime64(times[0])) / np.timedelta64(1, 's')
    for i, ref, has_candidate, disk, motion, err, degree in rows:
        if degree:
            status = 'candidate' if has_candidate and i == ref else 'tracked'
            if not has_candidate:
                status = 'relative'
        else:
            status, motion = 'unlinked', np.full(2, np.nan)
            if 0 < i < len(rows) - 1:
                left, right = rows[i - 1], rows[i + 1]
                dt = seconds[i + 1] - seconds[i - 1]
                if left[6] and right[6] and left[1] == right[1] and 0 < dt <= 2 * MAX_GAP:
                    frac = (seconds[i] - seconds[i - 1]) / dt
                    motion = (1 - frac) * left[4] + frac * right[4]
                    ref, has_candidate = left[1:3]
                    status = 'interpolated'
        yield i, ref, has_candidate, disk, motion, err, degree, status


def manual_check(rows, times, table):
    """Hold out one manual label, keeping its image, and compare at 50 MHz."""
    if table is None:
        return {}
    manual = CorrectionTable(table, times).rows
    checks = {}
    for i, ref, _, _, motion, _, degree, _ in rows:
        if times[i] not in manual or not degree:
            continue
        def shift(t):
            return np.array([manual[t][f'p{axis}0'] / F0**2 + manual[t][f'p{axis}1']
                             for axis in 'xy'])
        matches = [(shift(times[j]), other) for j, base, _, _, other, _, links_j, _ in rows
                   if base == ref and j != i and links_j and times[j] in manual]
        if matches:
            values, offsets = map(np.stack, zip(*matches))
            actual = shift(times[i])
            checks[i] = (norm(np.median(values, axis=0) - actual),
                         norm(np.median(values - offsets, axis=0) + motion - actual))
    return checks


def diagnostics(data, manual=None):
    times = [normalize_time(str(t)) for t in data['times']]
    if None in times:
        raise ValueError('Invalid UTC timestamp')
    rows = list(bracket(analyze(data), data['times']))
    checks = manual_check(rows, times, manual)
    for i, ref, has_candidate, disk, motion, err, degree, status in rows:
        candidate = rows[ref][3] if has_candidate else None
        # Candidate coefficients are diagnostics, never exported as reviewed corrections.
        trial = np.r_[candidate.a + motion, candidate.b] if candidate else np.full(4, np.nan)
        disk_offset = disk.a + disk.b if disk else np.full(2, np.nan)
        yield dict(time=times[i], reference=times[ref] if status != 'unlinked' else '',
                   status=status, links=degree, disk_channels=disk.channels if disk else 0,
                   disk_score=disk.score if disk else np.nan,
                   disk_x50=disk_offset[0], disk_y50=disk_offset[1],
                   relative_x50=motion[0], relative_y50=motion[1],
                   trial_ax=trial[0], trial_ay=trial[1], trial_bx=trial[2], trial_by=trial[3],
                   zero_error=err[0], chain_error=err[1], joint_error=err[2],
                   missing_hold=err[3], missing_interp=err[4],
                   manual_constant=checks.get(i, (np.nan, np.nan))[0],
                   manual_joint=checks.get(i, (np.nan, np.nan))[1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, nargs='+', help='Level 1 Stokes I HDFs or a sampled NPZ file')
    parser.add_argument('--manual', type=Path, help='Optional CSV for evaluation only')
    parser.add_argument('--output', type=Path, default=HERE / 'results' / 'anchor-pilot.tsv')
    args = parser.parse_args()
    if args.output.suffix != '.tsv':
        parser.error('Use a .tsv diagnostic file')
    if args.manual and args.manual.resolve() == args.output.resolve():
        parser.error('Choose an output path different from the manual table')
    if args.manual and not args.manual.is_file():
        parser.error('Manual evaluation file was not found')
    if len(args.input) == 1 and args.input[0].suffix == '.npz':
        with np.load(args.input[0]) as archive:
            data = dict(archive)
    else:
        data = sample(args.input)
    result = list(diagnostics(data, args.manual))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=result[0], delimiter='\t')
        writer.writeheader()
        for row in result:
            writer.writerow({k: '' if isinstance(v, float) and np.isnan(v) else v for k, v in row.items()})
    print(f'{len(result)} frames → {args.output}')


if __name__ == '__main__':
    main()
