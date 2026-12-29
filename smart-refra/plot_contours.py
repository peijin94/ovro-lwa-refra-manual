"""Compare the single-frame fit with manual corrections on local Level 1 cubes.

Run from the repository root with the app dependencies and matplotlib installed.
"""

import argparse
import json
from pathlib import Path
import sys

import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.collections import LineCollection
from matplotlib.patches import Circle
import matplotlib.patheffects as effects
import numpy as np
from skimage.measure import find_contours

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from auto_fit import refraction_fit_param
from corrections import CorrectionTable, normalize_time
from starter import _channel_snr, _image_arrays, _solar_radius_arcsec
from util import recover_fits_from_h5


def frequency_colors():
    """Use the same fixed MHz scale and color stops as the web panel."""
    palette = json.loads((ROOT / "frequency-colors.json").read_text())
    scale = mpl.colors.Normalize(palette["minMHz"], palette["maxMHz"], clip=True)
    cmap = mpl.colors.LinearSegmentedColormap.from_list("frequency", palette["colors"])
    return mpl.cm.ScalarMappable(norm=scale, cmap=cmap)


def solar_guides(ax, radius_arcsec):
    """Draw on fixed sky axes in arcminutes, independent of model offsets."""
    ax.set_aspect("equal")
    for line in (ax.axvline(0), ax.axhline(0)):
        line.set(color="#e1efff", lw=0.8, alpha=0.72, zorder=4)
        line.set_path_effects([effects.withStroke(linewidth=1.7, foreground="#09152b")])
    limb = Circle((0, 0), radius_arcsec / 60, fill=False, edgecolor="white",
                  lw=1.6, linestyle=(0, (0.1, 2.15)), capstyle="round", zorder=5)
    limb.set_path_effects([effects.withStroke(linewidth=2.6, foreground="#071324")])
    ax.add_patch(limb)


def offset(params, hz):
    return np.array([params[f"p{k}0"] / hz**2 + params[f"p{k}1"] for k in "xy"])


def compare(meta, data, manual):
    freqs, cube, x, y = _image_arrays(meta, data)
    header = meta["header"]
    if x is None or y is None or any(header.get(f"CUNIT{i}", "arcsec") != "arcsec" for i in (1, 2)):
        raise ValueError("Solar guides need sky coordinates in arcseconds")
    measured = _solar_radius_arcsec(meta)
    radius = measured or 960.0
    radius_label = f"{radius:.1f}″" if measured else "960″ (nominal)"
    fit = refraction_fit_param(meta=meta, data=data)
    available = np.isfinite(offset(fit, 50e6)).all()
    selected = [i for i in range(len(freqs) // 5, len(freqs)) if (_channel_snr(cube[i]) or 0) > 10]
    if not selected:
        raise ValueError("No channels pass SNR > 10")
    colors = frequency_colors()
    paths, hz = [], []
    for i in selected:
        level = 2e5 * (freqs[i] / freqs[0]) ** -0.1
        for path in find_contours(cube[i], level):
            paths.append(np.column_stack((np.interp(path[:, 1], np.arange(len(x)), x),
                                          np.interp(path[:, 0], np.arange(len(y)), y))))
            hz.append(freqs[i])

    white, gray = "#f3f7ff", "#c1d2e8"
    fig, axes = plt.subplots(1, 3, figsize=(16, 7.7), facecolor="#0b192b")
    fig.subplots_adjust(left=.063, right=.98, bottom=.225, top=.797, wspace=.085)
    fig.text(.047, .925, "Solar contours and the optical limb", color=white, size=22, weight="bold")
    fig.text(.048, .868, f'OVRO-LWA    /    {manual["Time"].replace("T", " ")} UTC    /    '
             f'{len(selected)} channels    /    X = 0 and Y = 0 in white    /    Dotted limb at {radius_label}',
             color=gray, size=12.5)
    for col, (title, params) in enumerate([
        ("Observed", None), ("Automatic fit", fit), ("Manual correction", manual)
    ]):
        ax = axes[col]
        ax.set_facecolor("#060f20")
        ax.set_title(title, color=white, fontsize=15, weight="bold", pad=10)
        if params is fit and not available:
            ax.text(.5, .85, "Insufficient channels", ha="center", transform=ax.transAxes, color=gray)
        else:
            lines = [(path - (offset(params, f) if params else 0)) / 60 for path, f in zip(paths, hz)]
            ax.add_collection(LineCollection(lines, colors=colors.to_rgba(np.array(hz) / 1e6),
                                             linewidths=.83, alpha=.88))
        solar_guides(ax, radius)
        ticks = [-90, -60, -30, 0, 30, 60, 90]
        ax.set(xlim=(-100, 100), ylim=(-100, 100), xticks=ticks, yticks=ticks)
        ax.tick_params(colors=gray, labelleft=col == 0, labelsize=10)
        ax.set_xlabel("Solar X (arcmin)", color=gray, fontsize=11)
        if col == 0:
            ax.set_ylabel("Solar Y (arcmin)", color=gray, fontsize=11)
        for spine in ax.spines.values():
            spine.set_color("#364a63")
    bar = fig.colorbar(colors, cax=fig.add_axes([.085, .118, .315, .017]), orientation="horizontal")
    bar.ax.tick_params(colors=gray)
    bar.set_label("Frequency (MHz)", color=gray, size=11)
    if available:
        diff = [np.linalg.norm(offset(fit, f) - offset(manual, f)) for f in (70e6, 50e6)]
        fig.text(.46, .122, f"Auto and manual shifts differ by {diff[0]:.0f}″ at 70 MHz and {diff[1]:.0f}″ at 50 MHz.",
                 color=white, fontsize=12)
    fig.text(.46, .066, "Bright emission near or beyond the limb can bias the fitted center.",
             color=gray, fontsize=12)
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--csv", type=Path, default=ROOT / "manual_corr.csv")
    parser.add_argument("--output", type=Path, default=HERE / "results")
    args = parser.parse_args()
    observations = []
    for path in sorted(args.data.glob("*.hdf")):
        header = recover_fits_from_h5(path, return_meta_only=True)["header"]
        if time := normalize_time(header.get("DATE-OBS")):
            observations.append((time, path))
    rows = CorrectionTable(args.csv, [t for t, _ in observations]).rows
    matches = [(t, p) for t, p in sorted(observations) if t in rows]
    if not matches:
        parser.error("No observation timestamps match the correction table")
    args.output.mkdir(exist_ok=True, parents=True)
    with PdfPages(args.output / "manual-comparison.pdf") as pdf:
        for i, (time, path) in enumerate(matches):
            meta, data = recover_fits_from_h5(path, return_data=True)
            fig = compare(meta, data, rows[time])
            if i == 0:
                fig.savefig(args.output / "manual-comparison.png", dpi=160)
            pdf.savefig(fig)
            plt.close(fig)


if __name__ == "__main__":
    main()
