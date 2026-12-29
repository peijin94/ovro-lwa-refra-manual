# OVRO-LWA Refraction Manual Correction Tool

Web app for interactively fitting **px0, py0, px1, py1** so that multi-frequency contour plots align across channels. The parameters define a per-channel spatial offset used in refraction correction:

- **x_offset** = px0 / f² + px1  
- **y_offset** = py0 / f² + py1  

where *f* is channel frequency in Hz. Results are written to a CSV (e.g. `manual_corr.csv`) keyed by the UTC observation time.

![OVRO-LWA refraction tool with Load context enabled, showing radio contours from channels 28–132 over AIA 304 Å and LASCO C2 images at 1.41× zoom](docs/screenshot.png)

## Background

At 13–87 MHz the apparent position of solar emission is displaced by frequency-dependent ionospheric refraction that scales approximately as 1/ν². The operational correction ([Zhang 2026, Zenodo](https://doi.org/10.5281/zenodo.22832312)) estimates the quiet-Sun disk centroid on each channel of a Level 1.0 multi-frequency cube, fits a two-parameter dispersion law per sky axis (`x = px0/f² + px1`, `y = py0/f² + py1`), and shifts every channel onto the fitted solar center. The real-time imaging pipeline applies this automatically (`lwasolarutl.refraction_corr`, `--do-refraction`); this app is its manual counterpart — inspect the cross-channel alignment yourself, adjust or auto-fit the four parameters, and build the correction table by hand.

---

## Setup

### 1. Download

```bash
git clone https://github.com/peijin94/ovro-lwa-refra-manual.git
cd ovro-lwa-refra-manual
```

### 2. Install dependencies

Requires Python 3.11 or newer. Python 3.12 is tested with the pinned dependencies.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt
```

You only need Node.js if you want to develop the UI itself (see `frontend/README.md` for the Vite workflow). Plain users never need `npm`: the backend serves the prebuilt UI from `frontend/dist`.

### 3. Get data

Put HDF5 image cubes in the `data/` directory — or, once the app is running, point it at any other folder with **Select data folder**. The app reads `DATE-OBS` from each HDF header. If it is missing or invalid, the app looks for a UTC timestamp such as `2024-11-21T183806Z` in the filename.

### 4. Run the app

```bash
python starter.py
```

This starts the backend at `http://127.0.0.1:8989` and opens it in your default browser automatically. Useful options:

- `PORT=8080 python starter.py` (or `--port 8080`) — run on a different port.
- `python starter.py --no-browser` — don't open a browser on startup.

Use **Auto** or the P0/P1 joysticks for one frame, or open [Smart-refra](#smart-refra-for-a-time-series) for a time series. Review and save the corrections before using **Update header(s)**.

---

## User Guide: How to Get px0, py0, px1, py1

### What you’re doing

You are choosing four numbers (**px0, py0, px1, py1**) so that when each channel’s contours are shifted by:

- **x_offset** = px0 / f² + px1  
- **y_offset** = py0 / f² + py1  

the contours line up across frequency. These coefficients are the apparent solar offsets, the same convention as the pipeline fit. The middle panel subtracts that offset from the contours; you adjust P0 and P1 until the alignment looks good, then **Commit** to save that row to the CSV. The CSV is the gold standard: the plots and the timeline read from it, and header updates write from it.

### Layout

Three columns: controls left, plots middle, files + fit history right.

- **Control** (left): P0 and P1 joysticks and numeric Px/Py, **Previous/Next file** buttons with the UTC observation time, **Auto** (automatic quiet-Sun fit, fills the working values), **Commit**, and **Un-commit** (removes the current file's CSV row).
- **Headers** (left, below Control): **Update header** writes the current file's CSV-committed row into its HDF header (`PX0/PY0/PX1/PY1`); **Update all headers** does this for every file with a CSV row.
- **Settings** (left) includes the contour value and power index, solar guides, SNR filter, cadence and a channel range plot. The plot shows the maximum finite pixel brightness temperature per channel in megakelvin (MK). Each horizontal tick pairs the original channel number with its frequency in MHz.
- **Contour** shows multi-channel contours with the current correction applied. “Draw Sun R⊙” displays the fixed X = 0 and Y = 0 axes and a dotted optical limb using the observation’s `RSUN_OBS` (960″ fallback). Bright emission near or beyond the limb can bias the fitted center. Compare opposing arcs of the diffuse radio disk, whose extent can vary with frequency.
  - **Red marks low frequencies** (long wavelengths) and **blue marks high frequencies** (short wavelengths). The panel and the comparison plots share a [fixed 18–87 MHz scale](frequency-colors.json). Filtering channels or changing frames preserves each frequency’s color. Frequencies outside the scale use the nearest endpoint color.
  - Use **+** and **−** to zoom from 0.5× to 16×. Scroll over a feature to zoom around it, or drag the sky to pan. **Reset** centers the Sun at 1×. The view stays in place as you step through frames. These controls leave the timeline and correction values unchanged.
  - Enable **Load context** to place the nearest available AIA 304 Å and LASCO C2 images behind the contours. Check the two UTC timestamps below the plot. The instruments have different cadences, so consecutive radio frames can share a background. The P0/P1 controls move only the radio contours.
  - The first lookup for each time and instrument uses the [Helioviewer API](https://api.helioviewer.org/docs/v2/api/index.html). Only the UTC and instrument ID go to Helioviewer. The app stores the timing metadata and original JPEG 2000 files in `{data folder}/../context/`. For example, `hdf/fch-I/` and `hdf/mfs-I/` share `hdf/context/`. Cached matches work offline. If a layer is unavailable, hover over its status for details.
- **Timeline** shows one block per file at its UTC observation time, using `DATE-OBS` or the filename timestamp as a fallback. Green marks committed frames, hollow blocks mark pending frames, and a cyan outline marks the current frame. Click a block to switch files.
  - Scroll over the track to zoom at the pointer, or use **+** and **−**. Drag the track, scroll horizontally, or slide the bar below it to pan.
  - **Locate frame** returns to the selected file after you pan away. **All** restores the full range. Zooming and panning preserve the active frame and working coefficients.
- **Files** (right): Data file list, data folder (changing the folder text and leaving the field, or pressing Enter, switches the data directory and re-reads every file header), and output CSV path with **Select .csv** (in-app server file browser; the chosen table becomes the working file).
- **Fit series** shares the timeline's visible UTC range. Each plot shows committed CSV values in green, the current working value in cyan, and HDF header values as orange triangles. Hover over a green point to inspect its value. The plots and interpolation exclude CSV rows from dates absent from the loaded observations. The original CSV remains intact.
  - **Interpolate** estimates uncommitted frames using linear, last-value, or spline interpolation. It uses eligible rows even when they are outside the zoomed view.

### Smart-refra for a time series

1. Select a Level 1 Stokes I HDF file (`.lev1_mfs_…image_I.hdf` or `.lev1_fch_…image_I.hdf`). Expand **Smart-refra** below **Auto**. **Timeline view** processes the visible interval, including both endpoints. **Full series** includes every timestamped file of the selected product in the folder. Each timestamp must be unique within the product.
2. Choose **CSV anchors** when you have already committed reliable corrections on either side of the interval. This is the default when at least two frames are committed and others need estimates. **Auto disk** searches for quiet, extended disks independently of the CSV. Bright off-limb structures can bias the disk center. Inspect the anchors before trusting the result.
3. **Span** limits the time between bounding anchors to 20 minutes by default. **Gap** limits the separation of adjacent observations. Auto uses 60 seconds for at least 10 frames with median cadence ≤30.5 seconds, or the span limit for sparser runs. The tracker skips long gaps and never extrapolates.
4. Click **Run preview**. You can cancel during processing. Purple blocks on the timeline and squares on the fit plots mark proposals. **Next proposal** steps through unsaved estimates. Toggle **Preview** to compare the contours with the previous alignment. Saved values take precedence. **Show fit** and **Show saved** let you compare an independent estimate on a committed frame.
5. Check the run summary and the current frame's offset at 50 MHz. **Tracked** means the tracker compared the same physical bands across time and applied a weighted correction to the frequency-dependent term. The weight reports how much of the measured deviation was used. **Linear** means the tracker used interpolation alone because the motion, band coverage or grid failed a check. The displayed channel range, SNR filter and cadence affect the contours only.
6. Use **CSV ↓** for the original estimates including anchors and **Quality ↓** for the per-frame diagnostics. Adjust an individual proposal with P0/P1 and **Commit** it, or use **Save N new** to append all remaining estimates, including linear fallbacks. Batch saving preserves existing corrections and refuses conflicting writes. **Clear preview** discards the run. Only the separate header buttons write to HDF files.

See the [tracker](smart-refra/track.py) and [manual comparison](smart-refra/external.md) for the method and its limitations.

### Param sources

The UI distinguishes four sources of correction values.

- **Committed** — rows in the output CSV. Shown in green in Fit series and on the timeline. Reload the page after external edits or changes from another tab.
- **Working** — the P0/P1 values in the frontend. Edits, joystick drags, and **Auto** only touch these (cyan dot); they vanish on reload unless committed.
- **Smart-refra** — temporary series estimates in purple. A working edit takes precedence over a preview. Switching folders or tables clears the proposals.
- **Header** — `PX0/PY0/PX1/PY1` attributes inside each HDF file, written by **Update header(s)** from committed rows and plotted as orange triangles.

### Step-by-step: Obtaining and saving px0, py0, px1, py1

1. **Choose data and output CSV**  
   - In **Files**, pick the HDF5 **Data file** (and **Select data folder** if you need to change the data directory).  
   - Optionally pick an existing table with **Select .csv** (default is `./manual_corr.csv`).

2. **Tune contour display (Settings)**  
   - **Contour value**: Base contour level (blur to apply).  
   - **Power-index**: Exponent for scaling level with frequency (blur to apply).  
   - **Channel range** shows all channels before filtering. Hover to read the channel, frequency and peak. Drag the upper grip for the start or the lower grip for the end, or click the plot to move the nearer cursor. The shaded range includes both endpoints. Release to refresh the contours.

     ![Channel range cursors at 28 and 132 with the peak for channel 57 shown at 53.77 MHz](docs/channel-range.png)

   - For fine adjustments, focus a cursor and use the arrow keys to move one channel at a time. The range stays selected across frames with the same channel count. A different count restores the default range.
   - **SNR > 10** keeps channels whose peak exceeds ten times the RMS in the upper-right corner (10% of each axis). **Cadence** samples the remaining channels. A cadence of 5 shows the first, sixth, eleventh, and so on.
   Use these so the contours are visible and not too crowded.

3. **Align contours with P0 and P1 (Control)**  
   - **P0** sets the frequency-dependent part of the offset (px0, py0).  
   - **P1** sets the constant part (px1, py1).  
   - Use the **joysticks** to drag, or type into **Px** and **Py** under P0 and P1.  
   - **Reset** sets that control’s values back to 0.  
   - Adjust until contours line up across frequency in the Contour panel.

4. **Save the parameters**  
   - Click **Commit**.  
   - The output CSV stores the UTC observation **Time** (with fractional seconds and no trailing “Z”) and **px0, px1, py0, py1**.
   - If a row with the same Time already exists, that row is updated instead of adding a duplicate.

5. **Move to the next file (optional)**  
   - Use **‹** / **›** in the Control header, the **Data file** dropdown, or click a block in the **Timeline** to change the data file.

6. **Repeat**  
   For each observation file, align contours, then **Commit**. The CSV accumulates (or updates) one row per time, giving you the **px0, py0, px1, py1** needed for refraction correction.

7. **Write back to headers (optional)**  
   - **Update header** stores the current file's committed CSV row as `PX0/PY0/PX1/PY1` header attributes so downstream tools can read the correction straight from the HDF file.  
   - **Update all headers** does this for every file that has a CSV row, skipping files without one. Only committed (CSV) values are ever written.

### Output CSV format

```csv
Time,px0,px1,py0,py1
2024-11-21T18:38:06.341,2.1132970174153646e+18,-4.3287509918212891e+02,-3.8650665283203130e+17,-6.7074890136718750e+01
```

- **Time** is the UTC observation timestamp with fractional seconds preserved. Trailing zeros are omitted.
- **px0, px1, py0, py1**: Scientific-notation values. They are the apparent solar offsets, **x = px0/f² + px1**, **y = py0/f² + py1**. The display and the pipeline correction subtract that offset.

### Matching observations and editing existing tables

- The display, commit, un-commit, and both header actions use the same UTC key. If neither the header nor filename supplies a time, the frame can be inspected but has no writable correction key.
- An older whole-second CSV row can match a fractional observation when there is only one distinct observation time in that second and the table contains no fractional timestamp in that second. Editing that row upgrades its timestamp to full precision. When multiple frames share a second, use their exact observation times.
- If several valid rows have the same UTC key, the last valid row supplies the displayed and exported coefficients. Commit consolidates duplicates for that key. Un-commit removes all rows for that key.
- Tables containing only `time,px0_smooth,py0_smooth` use zero for each absent P1 column. On the first commit, the app adds the missing columns and fills them with zeros for the other rows. Existing blank or non-finite coefficients remain invalid.
- Each browser tab remembers its folder and CSV across reloads. Selecting another folder, file, or table discards uncommitted edits and cancels any pending Auto result. A frame without a commit starts at zero unless interpolation is enabled.

### Tips

- **Select .csv** switches the working table and loads every valid row: the timeline, fit-series plots, current-frame coefficients, and header updates all follow the newly loaded file. Rows need a time plus finite px0 and py0 (`time`, `px0_smooth`, and `py0_smooth` are accepted). Blank or non-finite rows are skipped.
- If contours are missing, check the selected range, SNR filter and cadence. Adjust **Contour value** and **Power-index** in Settings. Leave the numeric field to apply the change.
- **Commit** uses the *current* data file’s timestamp. Use **‹** / **›** to select the correct file before committing.

---

## Summary

1. Put HDF5 files in `data/` and run `python starter.py`.
2. Select a **Data file** and optional **Out .csv** (via **Select .csv**).  
3. Adjust **Contour value** and **Settings** so contours are visible.  
4. Use **P0** and **P1** (joysticks or Px/Py) to align contours across frequency.  
5. Click **Commit** to write or update **Time, px0, px1, py0, py1** in the CSV.  
6. Use **‹** / **›** or the **Timeline** blocks to process more files and build the full correction table.  
7. Optionally push the table back into the data files with **Update header** / **Update all headers**.

## Development checks

Run these commands from the project root in your virtual environment.

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m scripts_test.test_hdf5
```

The regression tests use temporary synthetic cubes and CSVs. The last command separately checks any local cubes in `data/` in read-only mode. See the [frontend guide](frontend/README.md) for the development server, lint, and production build.
