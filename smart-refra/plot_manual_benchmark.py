"""Render manual_benchmark.py tables with the original Level 1 MFS frames."""
from pathlib import Path
import argparse
import csv
import json
from datetime import datetime
import warnings

import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Circle
import numpy as np
from astropy.io.fits.verify import VerifyWarning

from manual_benchmark import OUT
from track import read

HERE = Path(__file__).resolve().parent
INK, MUTED, GREEN, PLUM = "#102f46", "#506578", "#008273", "#994569"


def rows(path):
    with path.open() as fp:
        return list(csv.DictReader(fp, delimiter="\t"))


def examples(root, out, tests):
    palette = json.loads((HERE.parent / "frequency-colors.json").read_text())
    cmap = LinearSegmentedColormap.from_list("freq", palette["colors"])
    norm = plt.Normalize(palette["minMHz"], palette["maxMHz"])
    fig = plt.figure(figsize=(15, 9.1), facecolor="#0b1829")
    fg, soft = "#f4f8fd", "#bbcee1"
    fig.text(.054, .938, "Can the images recover a missing manual shift?", color=fg,
             fontsize=22, weight="bold")
    fig.text(.055, .891, "OVRO-LWA   /   Stokes I   /   Level 1 MFS   /   0.18 MK contours   /   Dotted optical limb   /   Errors relative to the hidden 50 MHz shift",
             color=soft, fontsize=12)
    for i, stamp in enumerate(["2024-02-28T17:12:07", "2025-03-28T17:42:08"]):
        row = next(r for r in tests if r["utc"].startswith(stamp))
        p, = root.rglob("*mfs*"+stamp.replace(":", "")+"Z.image_I.hdf")
        h, hz, data, scale, origin = read(p)
        bottom = .522 - .392*i
        fig.text(.055, bottom+.314, stamp.replace("T", " ")+" UTC", color=fg, fontsize=13.5, weight="bold")
        for j, (key, name) in enumerate([("", "Observed"), ("linear", "Time interpolation"),
                                        ("new", "Smart-refra"), ("manual", "Manual reference")]):
            ax = fig.add_axes([.047+.24*j, bottom, .222, .293], facecolor="#050e1c")
            if key:
                d50, d80 = [np.array([float(row[f"{key}_{k}{f}"]) for k in "xy"]) for f in (50, 80)]
                slope = (d50-d80)/(1-(50/80)**2)
            for f, plane in zip(hz, data):
                shift = d50 + slope*((50e6/f)**2-1) if key else np.zeros(2)
                x, y = [(origin[k]+np.arange(n)*scale[k]-shift[k])/60 for k, n in enumerate(plane.shape[::-1])]
                if np.nanmax(plane) > 1.8e5:
                    ax.contour(x, y, plane, levels=[1.8e5], colors=[cmap(norm(f/1e6))], linewidths=1.05)
            ax.axhline(0, color=fg, lw=.75, alpha=.6)
            ax.axvline(0, color=fg, lw=.75, alpha=.6)
            ax.add_patch(Circle((0, 0), h["RSUN_OBS"]/60, color=fg, fill=False, ls=":", lw=1.65, zorder=5))
            ax.set(xlim=(-84, 84), ylim=(-84, 84), aspect="equal", xticks=[-60,-30,0,30,60], yticks=[-60,-30,0,30,60])
            ax.tick_params(colors=soft, labelsize=9)
            ax.spines[:].set_color("#42576d")
            if j == 0:
                ax.set_ylabel("Y (arcmin)", color=soft)
            if i:
                ax.set_xlabel("X (arcmin)", color=soft)
            if key in ("linear", "new"):
                name += f"    {float(row[key+'_50']):.0f}″"
            ax.text(.04, .915, name, color=fg, fontsize=10.6, weight="bold", transform=ax.transAxes,
                    bbox={"facecolor":"#050e1c","edgecolor":"none","pad":2,"alpha":.85})
    cb = fig.colorbar(plt.cm.ScalarMappable(cmap=cmap, norm=norm), orientation="horizontal",
                      cax=fig.add_axes([.055,.043,.32,.014]), ticks=range(20,90,10))
    cb.ax.tick_params(colors=soft, labelsize=9)
    fig.text(.389, .037, "MHz      •      Two successful examples. Each prediction uses the two surrounding manual anchors.", color=soft, fontsize=11)
    fig.savefig(out / "examples.png", dpi=170)
    plt.close(fig)


def comparison(out, tests, shifts):
    fig = plt.figure(figsize=(13.6, 8.45))
    fig.text(.078, .938, "How much does tracking add between manual anchors?", fontsize=20, color=INK, weight="bold")
    fig.text(.079, .893, "OVRO-LWA   /   141 withheld MFS labels   /   50 MHz   /   One label hidden at a time   /   Maximum bracket of 20 minutes", fontsize=11.5, color=MUTED)
    top = fig.add_axes([.081,.556,.882,.248])
    ax = fig.add_axes([.081,.133,.39,.295])
    bx = fig.add_axes([.565,.133,.4,.295])
    for panel in (top, ax, bx):
        panel.spines[["right","top"]].set_visible(False)
        panel.spines[["bottom","left"]].set_color("#a9b9c6")
        panel.tick_params(colors=MUTED)
        panel.set_axisbelow(True)
        panel.grid(axis="y", color="#dbe3e9")
    day = [r for r in shifts if r["time"].startswith("2025-03-28")]
    top.set_title("28 March 2025    /    Observer’s signed offsets", loc="left", color=INK, weight="bold", pad=10)
    for k, color in zip("xy", (GREEN, PLUM)):
        top.plot([datetime.fromisoformat(r["time"]) for r in day], [float(r[k+"50"]) for r in day],
                 color=color, marker="o", ms=4.5, lw=1.3, label=k.upper())
    top.set_ylabel("Offset (arcsec)")
    top.xaxis.set_major_formatter(plt.matplotlib.dates.DateFormatter("%H:%M"))
    top.set_xlabel("Time (UTC)")
    top.legend(frameon=False,ncol=2,loc="upper right")
    x, y = np.array([[float(r[k+"_50"]) for r in tests] for k in ("linear","new")])
    ax.set_title("Agreement with the hidden label", loc="left", color=INK, weight="bold", pad=9)
    limit = 100*np.ceil(np.max(x)/100)
    ax.plot([0,limit],[0,limit],lw=1,ls="--",color=MUTED)
    for mask, label, color in [(x == y, "Interpolation retained", "#8f9fb2"), (x != y, "Tracking used", GREEN)]:
        ax.scatter(x[mask], y[mask], s=25, color=color, alpha=.83, label=f"{label} ({mask.sum()})")
    ax.set(xlim=(-40,limit), ylim=(-40,limit), xlabel="Interpolation error (arcsec)", ylabel="Smart-refra error (arcsec)")
    ax.legend(frameon=False, loc="upper left", fontsize=9.5)
    bx.set_title("Median distance from the manual position", loc="left", color=INK, weight="bold", pad=9)
    groups = [np.ones(len(x), bool), np.array([r["utc"]<"2024-07" for r in tests]), np.array([r["utc"]>="2024-07" for r in tests])]
    for d, key, color, sign in [(x,"Interpolation","#879caf",-.17),(y,"Smart-refra",GREEN,.17)]:
        v = [np.median(d[g]) for g in groups]
        bars = bx.bar(np.arange(3)+sign,v,.31,color=color,label=key)
        bx.bar_label(bars, fmt="%.1f″", padding=4, color=INK)
    bx.set_xticks(range(3), ["All 141","Development (72)","Later dates (69)"])
    bx.set_ylabel("Median error (arcsec)")
    bx.set_ylim(0,355)
    bx.legend(frameon=False, ncol=2, loc="upper right")
    fig.text(.081, .034, "Neighboring trials share anchors. The later dates are July 25, 2024 and March 28, 2025. The manual reference has its own uncertainty.", fontsize=10.5, color=MUTED)
    fig.savefig(out / "comparison.png",dpi=165)
    plt.close(fig)


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=VerifyWarning)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()
    tests = rows(args.output/"withheld.tsv")
    examples(args.data, args.output, tests)
    comparison(args.output, tests, rows(args.output/"shifts.tsv"))
