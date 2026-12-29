"""May 14 research diagnostic. Read original Stokes I HDFs, never write corrections."""
import argparse
import csv
import json
from pathlib import Path
import warnings

from astropy.io.fits.verify import VerifyWarning
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, LogNorm
from matplotlib.patches import Circle
import numpy as np
from scipy import ndimage as ndi

import anchor_pilot as pilot
from util import recover_fits_from_h5

HERE = Path(__file__).resolve().parent
OUT = HERE / "results/foxsi/may14"
MOVIE = "figs/ovro-lwa-aia304-20260514-frames.csv"
NORM = np.array([50e6**2, 50e6**2, 1, 1])
INK, SOFT, TEAL, PLUM = "#102e46", "#50687a", "#007b78", "#913965"


def read(path):
    with path.open(newline="") as fp:
        return list(csv.DictReader(fp))


def coefficients(rows):
    return np.array([[float(r[key]) for key in ("px0", "py0", "px1", "py1")]
                     for r in rows]) / NORM


def observations(root):
    frames = read(root / MOVIE)
    times = np.array([r["radio_utc"] for r in frames], dtype="datetime64[ms]")
    sec = (times - times[0]) / np.timedelta64(1, "s")
    keys = np.flatnonzero([r["correction"] == "manual" for r in frames])
    for path in ("manual_corr.csv", "release-20260514/manual_corr.csv"):
        rows = sorted((r for r in read(root / path) if r["Time"].startswith("2026-05-14")),
                      key=lambda r: r["Time"])
        np.testing.assert_array_equal(np.array([r["Time"] for r in rows], dtype=times.dtype), times[keys])
        np.testing.assert_allclose(coefficients(rows), coefficients(frames)[keys])
    params = np.column_stack([np.interp(sec, sec[keys], a) for a in coefficients(frames)[keys].T])
    np.testing.assert_allclose(params, coefficients(frames), atol=1e-9)
    np.testing.assert_array_equal(params[:, 2:], 0)
    assert len(times) == 146 and len(keys) == 29 and np.all(np.diff(sec) > 0)
    return times, sec, keys, params[:, :2]


def centroid(im, level):
    """Center of excess above the threshold, in the connected island of the maximum."""
    peak = np.unravel_index(np.nanargmax(im), im.shape)
    cut = im[peak] * level
    labels, count = ndi.label(im > cut, np.ones((3, 3)))
    y, x = np.where(labels == labels[peak])
    return np.average([x, y], axis=1, weights=im[y, x] - cut), count


def measure(files, times, path):
    with path.open("w", newline="") as fp:
        out = csv.writer(fp, delimiter="\t")
        out.writerow(["frame", "utc", "mhz", "peak_MK", "islands90",
                      "x90", "y90", "x80", "y80", "x60", "y60"])
        for i, file in enumerate(files):
            meta, cube = recover_fits_from_h5(file, return_data=True)
            h = meta["header"]
            assert np.datetime64(h["DATE-OBS"]) == times[i] and h["BUNIT"] == "K"
            assert all(h["CUNIT"+k] == "arcsec" and h["CDELT"+k] == 108 for k in "12")
            # Central 113 x 113 pixels only. Raw sky positions are in arcminutes.
            origin = np.array([h["CRVAL"+k] + (73 - h["CRPIX"+k])*108 for k in "12"]) / 60
            for hz, im in zip(meta["cfreqs"], cube[0, :, 72:185, 72:185]):
                if not np.any(np.isfinite(im)) or np.nanmax(im) <= 0:
                    continue
                xy, n = centroid(im, .90)
                centers = [xy, centroid(im, .80)[0], centroid(im, .60)[0]]
                out.writerow([i, h["DATE-OBS"], float(hz)/1e6, np.nanmax(im)/1e6, n,
                              *(origin + 1.8*np.array(centers)).ravel()])


def tracks(path, times, a):
    d = np.genfromtxt(path, names=True, delimiter="\t", dtype=None, encoding="utf-8")
    np.testing.assert_array_equal(d["utc"].astype(times.dtype), times[d["frame"]])
    f, channel = np.unique(d["mhz"], return_inverse=True)
    tb = np.full((len(times), len(f)), np.nan)
    raw = np.full((*tb.shape, 3, 2), np.nan)
    ix = d["frame"], channel
    tb[ix] = d["peak_MK"]
    raw[ix] = np.column_stack([d[k] for k in d.dtype.names[5:]]).reshape(-1, 3, 2)
    q = (50 / f)**2
    return f, tb, raw - q[None, :, None, None]*a[:, None, None, :]/60


def relative_motion(files, times, sec, keys):
    """Process independent runs so a missing subband elsewhere cannot change the grid."""
    motion = np.full((len(times), 2), np.nan)
    for ix in np.split(np.arange(len(times)), np.flatnonzero(np.diff(sec) > pilot.MAX_GAP) + 1):
        if np.isin(ix, keys).sum() < 3:
            continue
        data = pilot.sample([files[i] for i in ix])
        np.testing.assert_array_equal(data["times"].astype(times.dtype), times[ix])
        for sub, seconds in pilot.segments(data):
            edges, _ = pilot.links(data["images"][sub], data["hz"][sub[0]], data["origin"][sub],
                                   data["scale"][sub[0]], seconds)
            rel, labels = pilot.solve(len(sub), edges)
            assert len(np.unique(labels)) == 1
            motion[ix[sub]] = rel
    return motion


def holdout(times, sec, keys, a, motion, count=1):
    """Withhold a contiguous block of labels. Adjacent blocks may overlap."""
    group = np.cumsum(np.r_[0, np.diff(sec) > pilot.MAX_GAP])
    l, c, r = np.array([(i, j, k) for i, k in zip(keys, keys[count+1:])
                        if group[i] == group[k] for j in keys[(i < keys) & (keys < k)]]).T
    w = ((sec[c] - sec[l]) / (sec[r] - sec[l]))[:, None]

    def error(v):
        return pilot.norm(v[c] - ((1 - w)*v[l] + w*v[r]))

    errors = {"linear": error(a)}
    for product, d in motion.items():
        errors[product] = error(a - d)
        assert np.isfinite(errors[product]).all()
        print(product, "change in pilot A", (d[49] - d[20]).round(2),
              "wins", sum(errors[product] < errors["linear"]), "of", len(c))
    print("Median 50 MHz errors (arcsec)", {k: round(float(np.median(v)), 2) for k, v in errors.items()})
    with (OUT / f"holdout-{count}.tsv").open("w", newline="") as fp:
        table = csv.writer(fp, delimiter="\t")
        table.writerow(["left_utc", "withheld_utc", "right_utc", *[k+"_arcsec" for k in errors]])
        table.writerows(zip(times[l], times[c], times[r], *errors.values()))


def diagnostics(product, f, tb, pos):
    # Nine MFS bands centered at 43.25 through 80.00 MHz, each spanning 12 fine channels.
    q = (50/f)**2
    bands = np.rint((f - 20.2771)/4.59375).astype(int)
    good = (bands >= 5) & (bands <= 13) & (tb[20] > 2) & (tb[49] > 2)
    delta = (pos[49, good, 0] - pos[20, good, 0])*60
    v = np.linalg.lstsq(q[good, None], delta, rcond=None)[0][0]
    resid = delta - q[good, None]*v
    print(product, "channels", len(delta), "q projection", v.round(2), "RMS arcsec before/after",
          [round(float(np.sqrt(np.mean(pilot.norm(p)**2))), 2) for p in (delta, resid)])
    l, m, h = [np.flatnonzero(bands == b) for b in (5, 8, 13)]
    w = ((q[m] - q[h]) / (q[l] - q[h]))[:, None, None]
    curve = pos[:, m] - w*pos[:, l] - (1 - w)*pos[:, h]
    for j in (49, 74):
        assert np.all(tb[[20, j]][:, np.r_[l, m, h]] > 2)
        print(product, j, "median change in three-band residual (arcmin) at 90, 80, 60%",
              np.median(pilot.norm(curve[j] - curve[20]), axis=0).round(3))
    return f[good], delta, v


def style(ax):
    ax.tick_params(colors=SOFT, labelsize=10, length=3)
    ax.spines[["top", "right"]].set_visible(False)
    for side in ["bottom", "left"]:
        ax.spines[side].set_color("#adc0cc")
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#dbe5eb", lw=.7)


def timeline(times, sec, keys, a, f, tb, pos):
    fig = plt.figure(figsize=(14.4, 9))
    fig.text(.077, .941, "May 14, 2026   /   Manual offsets and the brightest radio emission",
             color=INK, weight="bold", fontsize=20)
    fig.text(.078, .897, "OVRO-LWA   •   146 Stokes I observations   •   29 manual anchors   •   117 interpolated corrections",
             color=SOFT, fontsize=12)
    t = sec/60
    steps = np.split(np.arange(len(t)), np.flatnonzero(np.diff(sec) > pilot.MAX_GAP)+1)
    axes = [fig.add_axes([.08, bottom, .829, height])
            for bottom, height in [(.648, .175), (.396, .18), (.136, .18)]]
    ticks = np.arange(np.datetime64("2026-05-14T18:35"), times[-1], np.timedelta64(10, "m"))
    for ax, label in zip(axes, ["A    Apparent displacement at 50 MHz", "B    Peak brightness temperature",
                                "C    Solar Y of the corrected 90% core   •   peak above 2 MK"]):
        style(ax)
        ax.set_title(label, loc="left", fontsize=12, color=INK, weight="bold", pad=9)
        ax.set_xlim(-.4, t[-1]+.4)
        ax.set_xticks((ticks-times[0])/np.timedelta64(1, "m"), [str(tick)[11:16] for tick in ticks])
        ax.tick_params(labelbottom=ax is axes[-1])
    axes[0].axhline(0, color=SOFT, lw=.75)
    for j, color in enumerate((TEAL, PLUM)):
        for ix in steps:
            axes[0].plot(t[ix], a[ix, j], lw=1.7, color=color)
        axes[0].scatter(t[keys], a[keys, j], s=38, color=color, ec="white", lw=.9, zorder=4, label="XY"[j])
    axes[0].legend(loc="lower right", bbox_to_anchor=(1, 1.01), ncol=2, frameon=False,
                   borderaxespad=0, fontsize=11)
    axes[0].set_ylabel("Offset (arcsec)", color=INK)
    for ax, data, cmap, norm, ticks, unit in [
            (axes[1], tb, "inferno", LogNorm(.2, 400), [.2, 1, 5, 20, 100, 400], "MK"),
            (axes[2], np.where(tb > 2, pos[:, :, 1], np.nan), "viridis",
             plt.Normalize(-5, 19), [-5, 0, 5, 10, 15, 19], "arcmin")]:
        ax.grid(False)
        ax.set_facecolor("#ebf0f4")
        for ix in steps:
            half = min((t[ix[1]]-t[ix[0]])/2, .20) if len(ix) > 1 else .12
            edges = np.r_[t[ix[0]]-half, (t[ix[:-1]] + t[ix[1:]])/2, t[ix[-1]]+half]
            fe = np.r_[f[0]-.1914, (f[1:]+f[:-1])/2, f[-1]+.1914]
            plot = ax.pcolormesh(edges, fe, data[ix].T, cmap=cmap, norm=norm, rasterized=True)
        ax.set_yticks([20, 40, 60, 80])
        ax.set_ylabel("Frequency (MHz)", color=INK)
        bar = fig.colorbar(plot, cax=fig.add_axes([.922, ax.get_position().y0, .011, .18]), extend="both")
        bar.set_ticks(ticks, labels=[str(v) for v in ticks])
        bar.outline.set_visible(False)
        bar.ax.set_title(unit, color=SOFT, fontsize=10, pad=9)
        bar.ax.tick_params(labelsize=9, colors=SOFT)
    axes[-1].set_xlabel("Time (UTC)", color=INK, labelpad=7)
    fig.text(.08, .038, "Dots mark manual times. Fine channels are shown at the nearest observation within each run. Gray marks gaps, missing bands or masked peaks.",
             fontsize=10, color=SOFT)
    fig.savefig(OUT / "timeline.png", dpi=170)
    plt.close(fig)


def detail(example, a, f, tb, pos, fit):
    meta, cube = recover_fits_from_h5(example, return_data=True)
    h = meta["header"]
    assert h["DATE-OBS"].startswith("2026-05-14T19:47:29")
    palette = json.loads((HERE.parent / "frequency-colors.json").read_text())
    cmap = LinearSegmentedColormap.from_list("frequency", palette["colors"])
    fig = plt.figure(figsize=(13.8, 9.2))
    fig.text(.069, .945, "When two sources compete, the brightest position can jump",
             color=INK, weight="bold", fontsize=20)
    fig.text(.070, .902, "14 May 2026   /   19:47:29 UTC   /   Manually corrected Stokes I   /   90% contours on separately scaled MFS images",
             color=SOFT, fontsize=11.5)
    for j, k in enumerate([5, 8, 13]):
        ax = fig.add_axes([.07+j*.313, .525, .243, .345])
        mhz = float(meta["cfreqs"][k])/1e6
        im = cube[0, k]/1e6
        rgb = cmap((mhz-palette["minMHz"])/(palette["maxMHz"]-palette["minMHz"]))
        x, y = [(h["CRVAL"+d] + (np.arange(256)+1-h["CRPIX"+d])*108 - a[b]*(50/mhz)**2)/60
                for b, d in enumerate("12")]
        top = np.nanmax(im)
        ax.imshow(im, extent=[x[0]-.9, x[-1]+.9, y[0]-.9, y[-1]+.9], origin="lower",
                  cmap="gray", interpolation="bilinear", vmin=0, vmax=top*1.25)
        ax.add_patch(Circle((0, 0), h["RSUN_OBS"]/60, color="white", fill=False, lw=1.3, ls=":"))
        ax.axvline(0, color="white", lw=.8, alpha=.64)
        ax.axhline(0, color="white", lw=.8, alpha=.64)
        for color, lw in [("#061321", 3.5), (rgb, 2.1)]:
            ax.contour(x, y, im, levels=[.9*top], colors=[color], linewidths=lw)
        ax.set(xlim=(-25, 15), ylim=(-11, 29), xticks=[-20, -10, 0, 10], yticks=[-10, 0, 10, 20])
        ax.tick_params(labelsize=9.5, colors=SOFT)
        ax.text(.045, .9, f"{mhz:.2f} MHz", transform=ax.transAxes, color="white", fontsize=12, weight="bold")
        ax.text(.045, .045, f"Peak {top:.2f} MK", transform=ax.transAxes, color="white", fontsize=10,
                bbox=dict(facecolor="black", edgecolor="none", pad=1))
        if j == 1:
            peaks = im[(ndi.maximum_filter(im, size=5) == im) & (im > .90*top)]
            print("MFS peaks above 90% (MK)", np.round(peaks, 3))
        if j == 0:
            ax.set_ylabel("Solar Y (arcmin)", color=INK)
        ax.set_xlabel("Solar X (arcmin)", color=INK)
    fig.text(.07, .447, "The dotted circle marks the optical limb. At 57.03 MHz both peaks exceed 90% of the maximum.",
             fontsize=10.5, color=SOFT)
    left, right = [fig.add_axes([x, .123, .394, .231]) for x in (.071, .555)]
    for ax in (left, right):
        style(ax)
        ax.set_xlabel("Frequency (MHz)", color=INK)
    left.set_title("The dominant peak changes in 20 seconds", loc="left", color=INK, weight="bold", fontsize=12, pad=22)
    right.set_title("Slower motion can resemble refraction", loc="left", color=INK, weight="bold", fontsize=12, pad=22)
    for ax, txt in [(left, "Corrected fine-channel core positions"), (right, "Corrected changes from 19:08:41.8 to 19:21:24.2 UTC")]:
        ax.text(0, 1.035, txt, transform=ax.transAxes, fontsize=10, color=SOFT)
    for i, label, color, marker in [(89, "19:47:29.0", TEAL, "o"), (90, "19:47:49.1", PLUM, "^")]:
        use = (f > 42) & (f < 82) & (tb[i] > 2)
        left.scatter(f[use], pos[i, use, 1], s=13, color=color, label=label, marker=marker)
    left.set(xlim=(42, 82), ylim=(0, 19.5), yticks=[0, 4, 8, 12, 16], ylabel="Solar Y (arcmin)")
    left.legend(frameon=False, fontsize=9, loc="upper left", markerscale=1.6)
    freq, delta, v = fit
    for j, color in enumerate((TEAL, PLUM)):
        right.scatter(freq, delta[:, j], s=11, color=color, alpha=.75, label="Δ"+"XY"[j])
        right.plot(freq, v[j]*(50/freq)**2, color=color, ls="--", lw=1.7)
    right.set(xlim=(40, 83), ylabel="Change (arcsec)")
    right.legend(frameon=False, ncol=2, fontsize=10, loc="upper right", markerscale=1.7)
    fig.text(.07, .033, "Left, each point is one fine channel above 2 MK. Right, dashed lines show the best 1/f² fit to motion remaining after manual correction.",
             fontsize=10.3, color=SOFT)
    fig.savefig(OUT / "source-evolution.png", dpi=180)
    plt.close(fig)


def contours(files, times, a):
    """Compare the same nine subbands at four hand-labeled times."""
    palette = json.loads((HERE.parent / "frequency-colors.json").read_text())
    cmap = LinearSegmentedColormap.from_list("frequency", palette["colors"])
    norm = plt.Normalize(palette["minMHz"], palette["maxMHz"])
    bg, fg, light = "#0a192a", "#f2f6ff", "#bfcfe1"
    fig = plt.figure(figsize=(15, 5.95), facecolor=bg)
    fig.text(.054, .913, "How the radio contours change after manual correction",
             color=fg, fontsize=20, weight="bold")
    fig.text(.055, .848, "14 May 2026   /   OVRO-LWA Stokes I   /   90% of each channel’s peak   /   Dotted optical limb   /   Crosshairs at solar center",
             color=light, fontsize=12)
    for j, i in enumerate((20, 49, 54, 74)):
        meta, cube = recover_fits_from_h5(files[i], return_data=True)
        h = meta["header"]
        ax = fig.add_axes([.05 + j*.239, .205, .216, .545], facecolor="#050f1e")
        ax.axvline(0, color=light, lw=.8)
        ax.axhline(0, color=light, lw=.8)
        ax.add_patch(Circle((0, 0), h["RSUN_OBS"]/60, color=fg, fill=False, lw=1.6, ls=":", zorder=4))
        n = 0
        for hz, im in zip(meta["cfreqs"], cube[0]):
            mhz = float(hz) / 1e6
            if not (41 < mhz < 82.3) or np.nanmax(im) < 2e6:
                continue
            x, y = [(h["CRVAL"+d] + (np.arange(256)+1-h["CRPIX"+d])*108 - a[i, b]*(50/mhz)**2)/60
                    for b, d in enumerate("12")]
            ax.contour(x, y, im, levels=[.9*np.nanmax(im)], colors=[cmap(norm(mhz))], linewidths=.85)
            n += 1
        ax.set(xlim=(-23, 11), ylim=(-4, 30), xticks=[-20,-10,0,10], yticks=[0,10,20,30], aspect="equal")
        ax.set_title(str(times[i])[11:21]+" UTC", color=fg, fontsize=13, weight="bold", pad=10)
        ax.text(.035, .905, f"{n} channels", transform=ax.transAxes, color=light, fontsize=10)
        ax.tick_params(colors=light)
        ax.set_xlabel("Solar X (arcmin)", color=light)
        ax.spines[:].set_color("#45617b")
        if j == 0:
            ax.set_ylabel("Solar Y (arcmin)", color=light)
    bar = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), orientation="horizontal",
                       cax=fig.add_axes([.057, .065, .381, .023]), ticks=range(20, 90, 10))
    bar.ax.tick_params(colors=light)
    fig.text(.458, .058, "MHz     •     Channels shown span 41.14–82.10 MHz. The 19:27 frame lacks one band.", color=light, fontsize=11)
    fig.savefig(OUT / "manual-contours.png", dpi=170)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event", type=Path, help="FOXSI directory with hdf, figs and manual_corr.csv")
    parser.add_argument("--reuse", action="store_true", help="Reuse the same event's local raw core and pilot files")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    times, sec, keys, a = observations(args.event)
    print(len(keys), "manual anchors,", len(times), "observations, change in A", (a[49] - a[20]).round(2))
    motion = {}
    for part in ["mfs", "fch"]:
        files = sorted((args.event / "hdf" / (part + "-I")).glob("*.lev1_*image_I.hdf"))
        assert len(files) == len(times)
        path = OUT / f"{part}-cores.tsv"
        rel = OUT / f"{part}-relative.tsv"
        if not args.reuse:
            measure(files, times, path)
            np.savetxt(rel, relative_motion(files, times, sec, keys), delimiter="\t",
                       header="relative_x50_arcsec\trelative_y50_arcsec")
        motion[part] = np.loadtxt(rel)
        f, tb, pos = tracks(path, times, a)
        fit = diagnostics(part, f, tb, pos)
        if part == "mfs":
            example = files[89]
    for count in (1, 2):
        holdout(times, sec, keys, a, motion, count)
    for i in [89, 90, 91]:
        k = np.flatnonzero((f > 48) & (f < 70) & (tb[i] > 2) & (pos[i, :, 0, 1] < 9))[-1]
        print(times[i], f[k:k+2], "change in position (arcmin)", pilot.norm(np.diff(pos[i, k:k+2, 0], axis=0)),
              "differential correction (arcsec)", pilot.norm(a[i])*abs(np.diff((50/f[k:k+2])**2)))
    contours(files, times, a)
    timeline(times, sec, keys, a, f, tb, pos[:, :, 0])
    detail(example, a[89], f, tb, pos[:, :, 0], fit)


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=VerifyWarning)
    main()
