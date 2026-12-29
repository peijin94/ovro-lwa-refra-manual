"""End-to-end correction API checks using small synthetic HDF files."""

import csv
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import h5py
import numpy as np
import pytest
from fastapi.testclient import TestClient

import starter
from corrections import normalize_time
from scripts_test.test_hdf5 import check_file


TIME = "2024-11-21T18:38:06"
NAME = "image.2024-11-21T183836Z.hdf"  # intentionally different from DATE-OBS
PARAMS = dict(px0=1.5e18, px1=-54, py0=-3.4e17, py1=93)
HEADER = "Time,px0,px1,py0,py1\n"


def cube(path, date=TIME, offset=0):
    freqs = np.array([50e6, 60e6, 70e6, 80e6, 85e6])
    y, x = (np.mgrid[:161, :161] - 80) * 30
    with h5py.File(path, "w") as f:
        ch = f.create_dataset("ch_vals", data=freqs[None])
        ch.attrs["arr_name"] = ["cfreqs"]
        ch.attrs["original_shape"] = [1, len(freqs), *y.shape]
        ch.attrs.update(dict(CDELT1=30., CDELT2=30., CRVAL1=0., CRVAL2=0.,
                             CRPIX1=81., CRPIX2=81., NAXIS1=161, NAXIS2=161))
        if date:
            ch.attrs["DATE-OBS"] = date
        for i, freq in enumerate(freqs):
            dx = PARAMS["px0"] / freq**2 + PARAMS["px1"] + offset
            dy = PARAMS["py0"] / freq**2 + PARAMS["py1"]
            image = np.where((x-dx)**2 + (y-dy)**2 <= 1330**2, 1e6, 100.)
            f[f"FITS_pol0ch{i:04d}"] = image[None, None]
    return freqs


def selection(root, out):
    return {"X-Data-Root": quote(str(root)), "X-Output-File": quote(str(out))}


@pytest.fixture
def client(tmp_path):
    cube(tmp_path / NAME)
    with TestClient(starter.app, headers=selection(tmp_path, tmp_path / "out.csv")) as c:
        yield c


def commit(client, filename=NAME, **changes):
    response = client.post("/api/commit-params", json={"filename": filename, **PARAMS, **changes})
    response.raise_for_status()
    return response.json()


def test_channel_peaks_include_unfiltered_data(client, tmp_path):
    with h5py.File(tmp_path / NAME, "r+") as f:
        f["FITS_pol0ch0000"][0, 0, 12, 9] = 2.5e6
        f["FITS_pol0ch0000"][0, 0, 5, 5] = np.inf
        f["FITS_pol0ch0001"][:] = np.nan
        f["FITS_pol0ch0002"][:] = 0
        f["FITS_pol0ch0003"][0, 0, -17:, -17:] = np.nan
    channels = client.get("/api/channel-list", params={"filename": NAME}).json()["channels"]
    assert [ch["peakTbK"] for ch in channels] == [2.5e6, None, 0, 1e6, 1e6]
    assert channels[0]["snr"] == 25000
    assert all(ch["snr"] is None for ch in channels[1:4])


def test_decode_cache_contours_and_fit(client, tmp_path, monkeypatch):
    check_file(tmp_path / NAME)
    original = starter.recover_fits_from_h5
    decodes = []

    def counted(path, **kwargs):
        if kwargs.get("return_data"):
            decodes.append(path)
        return original(path, **kwargs)

    monkeypatch.setattr(starter, "recover_fits_from_h5", counted)
    channels = client.get("/api/channel-list", params={"filename": NAME}).json()["channels"]
    assert len(channels) == 5 and all(ch["snr"] > 10 for ch in channels)
    query = dict(filename=NAME, channels="0,2,2,4", contour_value=200000)
    contours = client.get("/api/contours", params=query).json()
    assert contours["channels"] == [channels[i] for i in (0, 2, 4)]
    assert len(contours["contours"]) == 3
    assert contours["solarRadiusArcsec"] is None
    fit = client.post("/api/auto-fit", json={"filename": NAME}).json()
    assert fit["nUsed"] == 5
    for key in ("x", "y"):
        for ch in channels:
            def shift(params):
                return params[f"p{key}0"] / ch["freqHz"]**2 + params[f"p{key}1"]
            assert abs(shift(PARAMS) - shift(fit)) < 3
    assert len(decodes) == 1
    cube(tmp_path / NAME, offset=300)
    with h5py.File(tmp_path / NAME, "r+") as handle:
        handle["ch_vals"].attrs["RSUN_OBS"] = 971.1485
    updated = client.get("/api/contours", params=query).json()
    assert updated["solarRadiusArcsec"] == pytest.approx(971.1485)
    assert contours["contours"] != updated["contours"]
    assert len(decodes) == 2


def test_smooth_table_round_trip(client, tmp_path):
    out = tmp_path / "out.csv"
    out.write_text(f"time,px0_smooth,py0_smooth,note\n{TIME},1,2,first\n"
                   "2024-11-21T183836Z,3,4,keep\n2024-11-21T18:39:06,nan,5,bad\n")
    assert len(client.get("/api/param-series").json()["rows"]) == 2
    commit(client)
    rows = client.get("/api/workspace").json()["rows"]
    assert rows == [{"Time": TIME, **PARAMS},
                    dict(Time="2024-11-21T18:38:36", px0=3, py0=4, px1=0, py1=0)]
    assert client.post("/api/uncommit", json={"filename": NAME}).is_success
    with out.open() as stream:
        raw = list(csv.DictReader(stream))
    assert [r["note"] for r in raw] == ["keep", "bad"]
    assert raw[0]["px1"] == raw[0]["py1"] == "0"
    assert client.get("/api/param-series").json()["rows"] == rows[1:]


def test_duplicate_header_precedence_and_writes(client, tmp_path):
    out = tmp_path / "out.csv"
    out.write_text(HEADER + f"{TIME},1,2,3,4\n{TIME}.000Z,11,12,13,14\n{TIME},nan,2,3,4\n"
                   "2024-11-21T18:38:36,91,92,93,94\n")
    rows = client.get("/api/param-series").json()["rows"]
    assert len(rows) == 2 and rows[0]["px0"] == 11
    assert client.post("/api/load-params", json={"path": NAME}).json()["px0"] == 11
    for endpoint in ("update-header", "update-all-headers"):
        with h5py.File(tmp_path / NAME, "r+") as f:
            f["ch_vals"].attrs["PX0"] = -99
        assert client.post("/api/" + endpoint, json={"filename": NAME}).is_success
        assert client.get("/api/file-times").json()["files"][0]["params"]["px0"] == 11
    assert commit(client)["time"] == TIME
    assert out.read_text().count(TIME) == 1
    assert client.post("/api/uncommit", json={"filename": NAME}).json()["time"] == TIME
    assert client.get("/api/param-series").json()["rows"] == rows[1:]


def test_fractional_frames_and_legacy_seconds(client, tmp_path):
    cube(tmp_path / NAME, TIME + ".1000")
    out = tmp_path / "out.csv"
    out.write_text(HEADER + f"{TIME},1,2,3,4\n")
    assert client.get("/api/committed-times").json()["times"] == [TIME + ".1"]
    assert client.post("/api/load-params", json={"path": NAME}).json()["px0"] == 1
    other = "next.h5"
    cube(tmp_path / other, TIME + ".1000001")
    assert not client.post("/api/load-params", json={"path": NAME}).json()["found"]
    assert client.post("/api/update-all-headers").json()["updated"] == []
    commit(client)
    commit(client, other, px0=25)
    assert client.get("/api/committed-times").json()["times"] == [TIME, TIME + ".1", TIME + ".1000001"]
    assert client.post("/api/uncommit", json={"filename": NAME}).is_success
    assert client.get("/api/committed-times").json()["times"] == [TIME, TIME + ".1000001"]
    assert client.post("/api/update-all-headers").json()["updated"] == [other]


def test_no_clock_fallback_and_time_validation(client, tmp_path):
    cube(tmp_path / NAME, None)
    assert commit(client)["time"] == "2024-11-21T18:38:36"
    cube(tmp_path / "undated.h5", None)
    r = client.post("/api/commit-params", json={"filename": "undated.h5", **PARAMS})
    assert r.status_code == 422
    assert normalize_time("2024-11-21T133806.3410-0500") == TIME + ".341"
    assert normalize_time("2024-13-21T18:38:06") is None
    assert normalize_time(TIME + "oops") is None


def test_tab_paths_and_overlapping_commits(client, tmp_path):
    other = tmp_path / "第二 folder"
    other.mkdir()
    cube(other / NAME, TIME + ".2")
    tab = selection(other, other / "tab.csv")
    assert client.post("/api/commit-params", headers=tab, json={"filename": NAME, **PARAMS}).is_success
    assert not (tmp_path / "out.csv").exists()
    assert client.get("/api/committed-times", headers=tab).json()["times"] == [TIME + ".2"]
    cube(tmp_path / "next.h5", TIME + ".3")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda name: commit(client, name), [NAME, "next.h5"]))
    assert set(client.get("/api/committed-times").json()["times"]) == {TIME, TIME + ".3"}
    assert client.post("/api/update-all-headers", headers=tab).json()["updated"] == [NAME]
    with h5py.File(tmp_path / NAME) as f:
        assert "PX0" not in f["ch_vals"].attrs


def test_independent_api_clients(tmp_path, monkeypatch):
    monkeypatch.setattr(starter, "DATA_DIR", tmp_path)
    cube(tmp_path / NAME)
    a, b = TestClient(starter.app), TestClient(starter.app)
    for client, name in [(a, "a.csv"), (b, "b.csv")]:
        assert client.post("/api/output-file", json={"path": str(tmp_path / name)}).is_success
    commit(a)
    assert (tmp_path / "a.csv").exists()
    assert not (tmp_path / "b.csv").exists()


def test_partial_columns_preserve_existing_blanks_and_metadata(client, tmp_path):
    out = tmp_path / "out.csv"
    out.write_text(f"DATE-OBS,px0,px1,py0,note\n{TIME},1,2,3,first\n"
                   "2024-11-21T18:38:36,4,,6,missing\n2024-11-21T18:39:06,7,8,9,valid\n")
    commit(client)
    assert client.get("/api/committed-times").json()["times"] == [TIME, "2024-11-21T18:39:06"]
    with out.open() as stream:
        raw = list(csv.DictReader(stream))
    assert raw[0]["DATE-OBS"] == TIME and "Time" not in raw[0]
    assert raw[1]["px1"] == "" and raw[2]["px1"] == "8"
    assert raw[2]["py1"] == "0" and raw[2]["note"] == "valid"


def test_failed_replace_leaves_table_untouched(client, tmp_path, monkeypatch):
    out = tmp_path / "out.csv"
    original = HEADER + f"{TIME},1,2,3,4\n"
    out.write_text(original)

    def fail_replace(*args):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("corrections.os.replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        commit(client)
    assert out.read_text() == original
    assert set(tmp_path.iterdir()) == {out, tmp_path / NAME}
