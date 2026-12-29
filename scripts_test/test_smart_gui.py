"""Smart-refra previews, UTC matching and atomic batch saves in the GUI API."""

import csv
import json

import h5py
import pytest
from fastapi.testclient import TestClient

import starter
from scripts_test.test_corrections import PARAMS, cube, selection


@pytest.fixture
def series(tmp_path):
    files = []
    for second in (6, 16, 26, 36):
        name = f"ovro-lwa-352.lev1_mfs_10s.2024-11-21T1838{second:02d}Z.image_I.hdf"
        cube(tmp_path / name, date=f"2024-11-21T18:38:{second:02d}.4")
        with h5py.File(tmp_path / name, "r+") as f:
            f["ch_vals"].attrs.update(BUNIT="K", CUNIT1="arcsec", CUNIT2="arcsec")
        files.append(name)
    table = tmp_path / "anchors.csv"
    table.write_text("Time,px0,px1,py0,py1,note\n"
                     "2024-11-21T18:38:06,1.5e18,-54,-3.4e17,93,legacy\n"
                     "2024-11-21T18:38:36.4,1.5e18,-54,-3.4e17,93,last\n"
                     "2023-01-01T00:00:00,1,2,3,4,unrelated\n")
    with TestClient(starter.app, headers=selection(tmp_path, table)) as client:
        yield client, files, table


def preview(client, names, mode="csv", **options):
    response = client.post("/api/smart-refra", json=dict(files=names, mode=mode, **options))
    response.raise_for_status()
    assert response.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in response.iter_lines()]
    count = len(names) * (2 if mode == "disk" else 1)
    assert [e["done"] for e in events] == list(range(1, count + 1))
    assert all(e["total"] == count for e in events)
    return [e["row"] for e in events if "row" in e]


def payload(rows):
    def proposal(r):
        return dict(filename=r["filename"], time=r["time"], **r["params"])
    return dict(rows=[proposal(r) for r in rows if r["status"] != "manual" and r["params"]],
                anchors=[proposal(r) for r in rows if r["status"] == "manual"])


def test_read_only_preview_and_append(series, tmp_path):
    client, names, table = series
    original = table.read_bytes()
    images = {name: (tmp_path / name).read_bytes() for name in names}
    rows = preview(client, names[::-1])
    assert [r["filename"] for r in rows] == names
    assert [r["status"] for r in rows] == ["manual", "linear_disagreement", "linear_disagreement", "manual"]
    assert rows[0]["time"] == "2024-11-21T18:38:06.4"
    assert rows[0]["scatter"] is None
    assert rows[1]["channels"] == 5 and rows[1]["params"]["px0"] == pytest.approx(PARAMS["px0"])
    assert table.read_bytes() == original
    body = payload(rows)
    assert client.post("/api/smart-refra/commit", json=body).json() == {"added": 2}
    with table.open() as stream:
        assert [r["note"] for r in csv.DictReader(stream)] == ["legacy", "last", "unrelated", "", ""]
    assert len(client.get("/api/workspace").json()["rows"]) == 5
    assert all((tmp_path / key).read_bytes() == val for key, val in images.items())


def test_disk_scan_and_gap_policy(series):
    client, names, table = series
    for options in [dict(maxGap=9), dict(maxSpan=29)]:
        rows = preview(client, names, **options)
        assert all(r["status"] == "gap" and r["params"] is None for r in rows[1:-1])
    table.unlink()
    rows = preview(client, names, mode="disk")
    assert all(r["status"] == "disk" for r in rows)
    assert rows[0]["params"]["px0"] / 50e6**2 + rows[0]["params"]["px1"] == pytest.approx(546, abs=5)
    assert not table.exists()
    assert client.post("/api/smart-refra", json=dict(mode="csv", files=names)).status_code == 422


@pytest.mark.parametrize("changed", ["anchor", "target", "time"])
def test_stale_batch_cannot_partially_save(series, changed):
    client, names, table = series
    body = payload(preview(client, names))
    if changed == "time":
        body["rows"][1]["time"] = "2024-11-21T18:38:26"
    else:
        filename = names[0 if changed == "anchor" else 2]
        client.post("/api/commit-params", json={**PARAMS, "px1": 57, "filename": filename}).raise_for_status()
    before = table.read_bytes()
    assert client.post("/api/smart-refra/commit", json=body).status_code == 409
    assert table.read_bytes() == before


def test_reject_bad_inputs_and_report_decode_failure(series, tmp_path):
    client, names, table = series
    fch = names[0].replace("_mfs_", "_fch_")
    vpol = names[0].replace("_I.hdf", "_V.hdf")
    for name in [fch, vpol]:
        cube(tmp_path / name)
    for files in [[], [names[0]] * 2, [names[0], fch], [vpol], ["../" + names[0]]]:
        assert client.post("/api/smart-refra", json=dict(mode="disk", files=files)).status_code == 422
    failed = client.post("/api/smart-refra", json=dict(mode="disk", files=[fch]))
    assert "arcsec" in failed.json()["error"]
