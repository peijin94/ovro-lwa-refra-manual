"""Exercise normal and offline context lookups without live service calls."""

import base64
from io import BytesIO
import json

from fastapi.testclient import TestClient
from PIL import Image

import solar_context
import starter
from scripts_test.test_corrections import NAME, TIME, cube, selection


def test_context_registration_and_shared_cache(tmp_path, monkeypatch):
    root = tmp_path / "fch-I"
    root.mkdir()
    cube(root / NAME, TIME + ".4")
    cube(root / "second.hdf", TIME + ".9")
    client = TestClient(starter.app, headers=selection(root, tmp_path / "tbl.csv"))
    calls = []
    jp2 = BytesIO()
    Image.new("L", (32, 32), 128).save(jp2, format="JPEG2000")

    def fetch(endpoint, source, time):
        calls.append((endpoint, source, time))
        if endpoint == "getClosestImage":
            return json.dumps({
                "date": "2024-11-21 18:38:08", "width": 32, "height": 32,
                "refPixelX": 14.5, "refPixelY": 17.5, "scale": 1.123,
                "wcs": {"cdeltX": 1.0, "cdeltY": 1.0},
            }).encode()
        return jp2.getvalue()

    monkeypatch.setattr(solar_context, "_fetch", fetch)
    for file in (NAME, "second.hdf"):
        response = client.get("/api/context", params=dict(filename=file, source="aia304"))
        assert response.status_code == 200
        data = response.json()
        assert data["time"] == "2024-11-21T18:38:08"
        assert (data["left"], data["top"], data["width"], data["height"]) == (-14, 15, 32, 32)
        assert base64.b64decode(data["image"].split(",")[1]).startswith(b"\x89PNG")
    assert calls == [
        ("getClosestImage", "aia304", TIME + ".4"),
        ("getJP2Image", "aia304", "2024-11-21T18:38:08"),
        ("getClosestImage", "aia304", TIME + ".9"),
    ]
    assert len(list((tmp_path / "context/aia304").glob("*.jp2"))) == 1

    def offline(*args):
        raise TimeoutError("offline")

    monkeypatch.setattr(solar_context, "_fetch", offline)
    assert client.get("/api/context", params=dict(filename=NAME, source="aia304")).status_code == 200
    assert client.get("/api/context", params=dict(filename=NAME, source="lasco-c2")).status_code == 502
    assert client.get("/api/context", params=dict(filename=NAME, source="other")).status_code == 422
    assert client.get("/api/context", params=dict(filename="../other", source="aia304")).status_code == 400
    assert not list((tmp_path / "context/lasco-c2").iterdir())
