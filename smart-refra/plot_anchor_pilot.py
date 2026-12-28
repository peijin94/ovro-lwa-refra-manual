"""Render the two pilot diagnostic tables and the July MFS window."""
import csv
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Circle
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
ink, soft, blue, teal, orange = "#123047", "#536881", "#2866a0", "#008375", "#c05226"


def read(product):
    with (OUT / f"anchor-{product}.tsv").open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def july(data, rows, radius):
    ids = [i for i, row in enumerate(rows) if row["time"].startswith("2026-07-16")]
    event = next(i for i in ids if rows[i]["status"] == "interpolated")
    anchor = next(i for i in ids if rows[i]["status"] == "candidate")
    channel = np.argmin(abs(data["hz"][event] - 52.43e6))
    frequency = data["hz"][event, channel] / 1e6
    fig = plt.figure(figsize=(13.4, 8.9))
    fig.text(.058, .938, "Tracking the Sun through the July 16 burst", fontsize=21, weight="bold")
    fig.text(.059, .892, f"OVRO-LWA   /   Original {frequency:.2f} MHz MFS images   /   UTC   /   Crosshairs mark disk center and the dotted circle marks the optical limb.", color=soft, fontsize=11.5)
    for j, i in enumerate([event-1, event, anchor]):
        ax = fig.add_axes([.064 + j*.312, .452, .261, .393])
        img = data["images"][i, channel]
        dx, dy = data["scale"][i] / 60
        x, y = data["origin"][i] / 60 - np.array([dx, dy]) / 2
        extent = (x, x+dx*img.shape[1], y, y+dy*img.shape[0])
        ax.imshow(img/1e6, origin="lower", extent=extent, cmap="inferno", vmin=0, vmax=.6, interpolation="nearest")
        ax.axvline(0, color="white", lw=.7, alpha=.6)
        ax.axhline(0, color="white", lw=.7, alpha=.6)
        ax.add_patch(Circle((0, 0), radius/60, fill=False, lw=1.8, color="#51f5ed", ls=":"))
        label = ["Disk candidate", "No usable links", "Selected reference"][j]
        ax.set_title(rows[i]["time"][11:] + "   /   " + label, fontsize=11.7, weight="bold", loc="left", pad=9)
        ax.text(.04, .045, f"Peak  {np.nanmax(img)/1e6:.2f} MK", color="white", transform=ax.transAxes,
                fontsize=10.5, bbox=dict(facecolor="#132039", edgecolor="none", alpha=.84, pad=3))
        ax.set(xlim=(-70,70), ylim=(-70,70), xlabel="Solar X (arcmin)")
        if not j:
            ax.set_ylabel("Solar Y (arcmin)")
        ax.set_xticks([-60,-30,0,30,60])
        ax.set_yticks([-60,-30,0,30,60])
    times = np.array([rows[i]["time"] for i in ids], dtype="datetime64[ms]")
    t = (times - times[ids.index(event)]) / np.timedelta64(1, "s")
    ax = fig.add_axes([.079, .127, .858, .212])
    ax.set_title("Estimated dispersive change at 50 MHz relative to the selected reference", loc="left", weight="bold", fontsize=13, pad=12)
    ax.grid(axis="y", color="#dce5ed")
    ax.axvline(t[ids.index(anchor)], color=soft, ls=":", lw=1.3)
    ax.axvline(0, color=orange, ls="--", lw=1.1)
    for axis, col in [("x", blue), ("y", teal)]:
        shift = np.array([float(rows[i][f"relative_{axis}50"]) for i in ids])
        measured = np.asarray(ids) != event
        ax.plot(t[measured], shift[measured], "-o", label=axis.upper(), lw=1.8, color=col, ms=6)
        ax.scatter([0], shift[~measured], s=75, marker="D", edgecolor=orange, color="white", linewidth=1.8,
                   zorder=5, label="Interpolated" if axis == "x" else None)
    ax.legend(ncol=3, frameon=False, loc="lower left")
    ax.set(xlabel="Seconds from 18:54:46.6 UTC", ylabel="Shift (arcsec)", xlim=(-157,128))
    fig.text(.058,.031,"Images are clipped at 0.6 MK to reveal the extended emission. The burst estimate uses the 50.2 s span between neighboring measurements.",fontsize=10.8,color=soft)
    fig.savefig(OUT / "anchor-july.png", dpi=165)
    plt.close(fig)


def comparison(fch, mfs):
    fig = plt.figure(figsize=(13.4, 6.1))
    fig.text(.05,.906,"How well does the pilot predict a withheld measurement?",fontsize=19.5,weight="bold")
    fig.text(.051,.838,"Median radial error in arcseconds   /   Lower is better   /   Only epochs scored by both methods are compared",fontsize=11.8,color=soft)
    cases = [(fch, "chain_error", "joint_error", "FCH  ·  Time links"),
             (mfs, "chain_error", "joint_error", "MFS  ·  Time links"),
             (fch, "missing_hold", "missing_interp", "FCH  ·  Missing frame"),
             (mfs, "missing_hold", "missing_interp", "MFS  ·  Missing frame"),
             (fch, "manual_constant", "manual_joint", "Manual  ·  Missing row")]
    ax = fig.add_axes([.28, .268, .65, .477])
    for i, (rows, key, trial, name) in enumerate(cases):
        pairs = np.array([[float(row[key]), float(row[trial])] for row in rows if row[key] and row[trial]])
        x, y = np.median(pairs, axis=0)
        ax.plot([x,y],[i,i],color="#b6c5d2",lw=3)
        ax.scatter(x,i,color=soft,s=78,zorder=4)
        ax.scatter(y,i,color=teal if y < x else orange,s=86,zorder=5)
        ax.text(min(x,y)-4,i,f"{min(x,y):.1f}",ha="right",va="center",fontsize=11)
        ax.text(max(x,y)+4,i,f"{max(x,y):.1f}",ha="left",va="center",fontsize=11)
        ax.text(-19,i,f"{name}   ({len(pairs)})",ha="right",va="center",fontsize=11.4,weight="bold")
    ax.set(xlim=(-12,215),ylim=(4.5,-.5),yticks=[],xticks=[0,50,100,150,200])
    ax.grid(axis="x",color="#dce5ed")
    for x,col,t in [(.505,soft,"Baseline"),(.648,teal,"Pilot improves"),(.818,orange,"Pilot worsens")]:
        fig.text(x,.765,"●  "+t,color=col,fontsize=11.1,weight="bold")
    fig.text(.051,.151,"Time links compare adjacent accumulation with a joint fit against withheld bands. Missing frames compare carrying forward the last position with interpolation.",color=soft,fontsize=10.4)
    fig.text(.051,.095,"The manual check predicts a missing 50 MHz offset from the other three labels, with and without measured motion. Those labels come from a single 90 s interval.",color=soft,fontsize=10.4)
    fig.savefig(OUT / "anchor-comparison.png",dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    plt.rcParams.update({"text.color": ink, "axes.labelcolor": ink, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.spines.left": False, "axes.edgecolor": "#dce5ed",
                         "xtick.color": soft, "ytick.color": soft, "ytick.major.size": 0})
    fch, mfs = read("fch"), read("mfs")
    comparison(fch, mfs)
    with np.load(HERE / "data" / "anchor-mfs.npz") as archive:
        assert np.array_equal(archive["times"].astype("datetime64[us]"),
                              np.array([r["time"] for r in mfs], dtype="datetime64[us]"))
        july(dict(archive), mfs, 943.78)  # RSUN_OBS in arcsec from the July 16 header.
