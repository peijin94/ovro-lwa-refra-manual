# Contour data API contract

The frontend expects a JSON API exposed by the Python backend that provides
multi-channel contour data derived from FITS/HDF5 inputs.

## Endpoints

1. `GET /api/channel-list?filename=...` returns `channels` for the entire cube. The range selector plots each channel's peak in MK against its original index, with the corresponding measured frequency in MHz. Missing peaks leave gaps in the trace.
2. The UI applies the inclusive index range, optional SNR > 10 filter and cadence in that order. Cadence counts the remaining channels, starting at the first one.
3. `GET /api/contours?filename=...&contour_value=200000&value_power_index=-0.1&channels=28,33,38` computes contours for the unique requested indices in order. An empty `channels` list selects none. If the parameter is omitted, the first `max_channels` channels are used (default 128). The renderer draws every returned path.

The contour response has this form.

```json
{
  "solarRadiusArcsec": 971.15,
  "channels": [
    {
      "id": "ch0001",
      "index": 0,
      "freqHz": 5.0e7,
      "peakTbK": 1250000,
      "snr": 30.5
    }
  ],
  "contours": [
    {
      "channelId": "ch0001",
      "level": 1,
      "points": [
        { "x": -10.5, "y": -3.2 },
        { "x": -10.1, "y": -3.0 }
      ]
    }
  ],
  "spatialExtent": {
    "xMin": -20.0,
    "xMax": 20.0,
    "yMin": -20.0,
    "yMax": 20.0
  }
}
```

### Field definitions

- `solarRadiusArcsec` gives the apparent optical radius from `RSUN_OBS` in arcseconds. It is `null` if missing, nonfinite or nonpositive. The viewer falls back to 960″. The dotted limb and zero axes remain fixed in sky coordinates.
- `channels`: one entry per requested channel
  - `id`: unique channel identifier string (referenced by `channelId`).
  - `index`: zero-based channel index in the original cube.
  - `freqHz`: channel center frequency in Hz. The viewer uses this value to color contours from red at low frequencies to blue at high frequencies on the [shared MHz scale](../frequency-colors.json).
  - `peakTbK`: maximum finite pixel in the decoded channel image (K), or `null` when no finite pixel exists. The measurement covers the full image, including emission outside the solar disk.
  - `snr`: peak divided by the RMS of the last 10% of rows and columns, or `null` when undefined. A channel can have a valid peak even if its corner RMS is unavailable or zero.
- `contours`: list of contour polygons
  - `channelId`: channel `id` this contour belongs to.
  - `level`: per-channel contour level in data units, computed as
    `contourValue * (freqHz / freq0) ** valuePowerIndex`, where `contourValue`
    and `valuePowerIndex` are UI parameters and `freq0` is the first channel's
    frequency.
  - `points`: array of `{x, y}` vertices in **physical coordinates**, derived
    from FITS header information (e.g. CRVAL/CDELT, or project-specific keys).
- `spatialExtent`: global x/y range before offsets
  - `xMin`, `xMax`, `yMin`, `yMax`: extrema of all contour coordinates,
    useful for sanity checks and potential future auto-scaling.

## Frequency-dependent offsets

On the frontend, each point `(x, y)` in `points` is shifted per channel
according to:

- `x_offset = px0 * (1 / freqHz^2) + px1`
- `y_offset = py0 * (1 / freqHz^2) + py1`

The coefficients describe the apparent displacement of the Sun. The app renders each corrected point at `(x - x_offset, y - y_offset)`. The P0
joystick controls `px0` and `py0` (large range ~[-2e19, 2e19]) and the P1
joystick controls `px1` and `py1` (range ~[-3000, 3000]).


### Optional context images

Request `GET /api/context?filename=<file>&source=aia304` and the same endpoint
with `source=lasco-c2` independently. Each lookup uses the selected radio
frame's observation time. It returns a grayscale PNG data URI in `image`, the
matched UTC in `time`, and the image's sky extent in arcseconds. `left` and
`top` give the upper-left outer edge. `width` and `height` are positive.
Use `(left, -top)` in a downward-positive SVG with the same angular units.
The backend uses the FITS plate scale, keeping apparent angles on the same
scale as the radio contours. The JP2s are already north-up.

The [Helioviewer API](https://api.helioviewer.org/docs/v2/api/index.html)
supplies SDO/AIA 304 Å (13) and SOHO/LASCO C2 (4). A failed layer returns an
error independently of the other image and the radio contours. The client
drops stale responses when switching files, switching folders or turning
context off.
