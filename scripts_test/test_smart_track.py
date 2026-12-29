"""Blind, bracketed, time matching and source evolution checks for smart-refra."""
from pathlib import Path
import sys
from zipfile import ZipFile

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "smart-refra"))
import manual_benchmark as bench
import track


def test_extreme_channel_is_masked_before_image_clipping():
    data = np.ones((7, 3, 3)) * 5e5
    data[0] *= 1000  # retain a bright solar burst
    data[2] *= 1e17
    data[4] = np.nan
    np.testing.assert_array_equal(np.flatnonzero(track.outliers(data)), [2, 4])


def test_irregular_bracket_separates_chromatic_linear_motion():
    # Every frequency starts in a different place and moves with its own velocity.
    q = np.linspace(.36, 2.2, 10)
    a = np.array([[230., -80.], [400., -570.]])
    b = np.array([[-220., 60.], [450., -500.]])
    w = .3
    delta = np.array([350., 160.])
    linear = a*(1-w) + b*w
    end = q[:, None]*(b-a)[0] + (b-a)[1]
    end += 20 * np.column_stack([np.sin(q*5), np.cos(q*3)])
    u = w*end + q[:, None]*delta
    v = (1-w)*end - q[:, None]*delta
    dup = lambda x: np.stack([x, x], axis=1)
    result = track.refine(a, b, w, q, dup(u), dup(v), 60.)
    assert result.status == "tracked" and .95 < result.weight <= 1
    np.testing.assert_allclose(result.ab[1], linear[1])
    np.testing.assert_allclose(result.ab[0], linear[0]+delta*result.weight)
    # Opposite excursions in the low and high bands must not shift the whole sky.
    u[:5] -= q[:5, None]*delta*1.5
    v[:5] += q[:5, None]*delta*1.5
    rejected = track.refine(a, b, w, q, dup(u), dup(v), 60.)
    assert rejected.status == "linear_disagreement"
    np.testing.assert_allclose(rejected.ab, linear)


def test_bad_endpoints_and_missing_bands():
    q = np.linspace(.36, 2.2, 10)
    ab = np.zeros((2, 2))
    u = q[:, None, None]*np.ones((10, 2, 2))*500
    assert track.refine(ab, ab, .5, q, u, u*.2, 60).weight == 0
    assert track.refine(ab, ab, .5, q[:4], u[:4], -u[:4], 60).status == "linear_support"
    assert track.refine(ab, ab, .5, q*.1, u, -u, 60).weight == 0


def test_matching_band_centers_and_wcs_sign():
    hz = np.linspace(34, 84, 12)*1e6
    scale = np.array([-60., 60.])
    y, x = np.mgrid[:128, :128]
    def image(delta, skip):
        shifts = (50e6/hz[:, None])**2 * delta
        r = np.hypot((x-64)*scale[0] - shifts[:, 0, None, None],
                     (y-64)*scale[1] - shifts[:, 1, None, None])
        return track.Image(np.delete(hz, skip), np.delete(6e5*np.exp(-(r/550)**2), skip, axis=0),
                           scale, -64*scale)
    images = [image([0, 0], 2), image([370, -180], 4), image([0, 0], 8)]
    z = np.zeros((2, 2))
    fit = track.between(images, z, z, .45)
    assert fit.channels == 9
    np.testing.assert_allclose(fit.ab[0], [370, -180], atol=12)


def test_manual_matching_gap_and_no_extrapolation(tmp_path, monkeypatch):
    times = ["2024-05-14T00:00:%02d.4" % i for i in (0, 10, 20, 30, 40, 50)]
    times += ["2024-05-14T00:04:%02d.4" % i for i in (0, 10, 20, 30)]
    manual = tmp_path / "manual.csv"
    manual.write_text("time,px0,py0,px1,py1\n2024-05-14 00:00:10,2.5e15,5e15,30,-40\n"
                      "2024-05-14 00:04:20,0,0,50,-30\n")
    monkeypatch.setattr(track, "read", lambda i, _: {"DATE-OBS": times[i]})
    rows = list(track.estimate(range(len(times)), manual))
    assert rows[0][1].status == rows[-1][1].status == "unbracketed"
    assert rows[1][1].status == "manual" and rows[2][1].status == "gap"
    assert rows[2][1].ab is None
    np.testing.assert_array_equal(rows[1][1].ab, [[1, 2], [30, -40]])
    assert rows[1][1].csv_row(times[1])["py0"] == 5e15
    np.testing.assert_array_equal(track.unpack(track.pack(times[1], rows[1][1].ab)), rows[1][1].ab)


def test_zip_rejects_inexact_seconds_and_ignores_finder_sidecars(tmp_path):
    p = tmp_path / "data.zip"
    with ZipFile(p, "w") as z:
        z.writestr("__MACOSX/._test.csv", b"\xff")
        z.writestr("folder/wrong-date.csv", "time,px0,py0,px1,py1\n2024-05-14 16:54:52,1,2,3,4\n"
                   "2024-05-14 16:55:03,2.5e15,5e15,30,40\n")
    rows = bench.labels(p)
    t = track.datetime.fromisoformat("2024-05-14T16:55:03.56")
    matched = bench.match(rows, {"2024-05-14T16:55:03": (t, Path("frame"))}, tmp_path)
    assert len(matched) == 1
    np.testing.assert_array_equal(matched[0][2], [[1, 2], [30, 40]])
