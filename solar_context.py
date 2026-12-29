"""Nearest north-up Helioviewer observations, shared by the web UI and movie."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image

SOURCES = {"aia304": 13, "lasco-c2": 4}
_API = "https://api.helioviewer.org/v2"
_locks = [Lock() for _ in range(32)]


@dataclass(frozen=True)
class ContextImage:
    path: Path
    time: str
    # Edges, not pixel centers, in helioprojective arcseconds.
    left: float
    top: float
    width: float
    height: float

    def payload(self) -> dict:
        # Keep the JP2 and its embedded FITS header on disk. Send a browser-sized
        # grayscale PNG and the extent of the original image in sky coordinates.
        with Image.open(self.path, formats=["JPEG2000"]) as image:
            if image.width >= 4096 and image.height >= 4096:
                image.reduce = 2
            image.load()
            buf = BytesIO()
            image.convert("L").save(buf, format="PNG", compress_level=2)
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        return dict(time=self.time, left=self.left, top=self.top, width=self.width,
                    height=self.height, image="data:image/png;base64," + encoded)


def _fetch(endpoint: str, source: str, utc: str) -> bytes:
    query = urlencode({"sourceId": SOURCES[source], "date": utc + "Z"})
    req = Request(f"{_API}/{endpoint}/?{query}", headers={"User-Agent": "OVRO-LWA-refraction/1"})
    with urlopen(req, timeout=18) as response:
        data = response.read(16 * 1024 * 1024 + 1)
    if not data or len(data) > 16 * 1024 * 1024:
        raise ValueError("Invalid Helioviewer response size")
    return data


def _save(path: Path, data: bytes):
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.close()
            Path(tmp.name).replace(path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _metadata(raw: bytes):
    info = json.loads(raw)
    actual = datetime.fromisoformat(info["date"]).isoformat()
    w, h = int(info["width"]), int(info["height"])
    # Helioviewer's 'scale' normalizes to 1 AU. Use the original FITS
    # plate scale to match apparent sky angles in the radio frame.
    sx, sy = (float(info["wcs"][key]) for key in ("cdeltX", "cdeltY"))
    x, y = float(info["refPixelX"]), float(info["refPixelY"])
    if not (0 < w <= 8192 and 0 < h <= 8192 and 0 < sx < 100 and 0 < sy < 100
            and math.isfinite(x) and math.isfinite(y)):
        raise ValueError("Invalid solar image dimensions or plate scale")
    return actual, w, h, x, y, sx, sy


def nearest(root: Path, source: str, utc: str) -> ContextImage:
    """Cache the exact time lookup separately so adjacent frames can share a JP2."""
    if source not in SOURCES:
        raise ValueError("Unknown solar image source")
    folder = root.parent / "context" / source
    if not folder.resolve().is_relative_to(root.parent.resolve()):
        raise ValueError("Context directory points outside the data parent")
    folder.mkdir(parents=True, exist_ok=True)
    lookup = folder / (datetime.fromisoformat(utc).strftime("%Y%m%dT%H%M%S.%f") + ".json")
    with _locks[hash(lookup) % len(_locks)]:
        if lookup.is_file() and not lookup.is_symlink():
            try:
                meta = _metadata(lookup.read_bytes())
            except (KeyError, TypeError, ValueError):
                meta = None
        else:
            meta = None
        if meta is None:
            raw = _fetch("getClosestImage", source, utc)
            meta = _metadata(raw)
            _save(lookup, raw)
    actual, w, h, x, y, sx, sy = meta
    path = folder / (actual.replace(":", "").replace("-", "") + ".jp2")
    with _locks[hash(path) % len(_locks)]:
        try:
            if path.is_symlink():
                raise ValueError("Unexpected image symlink")
            with Image.open(path, formats=["JPEG2000"]) as image:
                if image.size != (w, h):
                    raise ValueError("Incorrect cached dimensions")
        except (OSError, ValueError):
            data = _fetch("getJP2Image", source, actual)
            with Image.open(BytesIO(data), formats=["JPEG2000"]) as image:
                if image.size != (w, h):
                    raise ValueError("Image dimensions disagree with metadata")
                image.load()
            _save(path, data)
    # Helioviewer already rotates LASCO north up. JP2 scanlines run top to
    # bottom, whereas FITS CRPIX2 counts from the bottom, starting at one.
    return ContextImage(path, actual, (0.5 - x) * sx, (h + 0.5 - y) * sy, w * sx, h * sy)
