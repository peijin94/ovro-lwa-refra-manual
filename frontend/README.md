# Contour alignment frontend

The React and TypeScript app displays D3 contours for selected channels of an OVRO-LWA HDF5 cube. The [user guide](../README.md) covers the fitting workflow and CSV format.

## Development

Start the Python backend from the project root.

```bash
python starter.py --no-browser
```

In a second terminal, start Vite.

```bash
cd frontend
npm ci
npm run dev
```

Open the URL printed by Vite, normally `http://localhost:5173`. Vite proxies `/api` to `http://127.0.0.1:8989`. If the backend uses another port, run e.g. `BACKEND_URL=http://127.0.0.1:8080 npm run dev`.

## Data flow

- Each tab stores its selected folder and CSV in session storage. Requests carry the URL-encoded paths in `X-Data-Root` and `X-Output-File`. Empty headers select server defaults. API clients without these headers can use the path-setting endpoints with a cookie jar.
- `GET /api/workspace` returns the resolved paths, file metadata and the effective CSV series for that selection. The backend resolves UTC keys and duplicate rows. The UI compares full timestamp strings and uses relative times for interpolation and plot positions. The timeline and plots share a window bounded by the earliest and latest observations. Interpolation uses the observed UTC dates regardless of zoom.
- The [contour API](CONTOUR_API.md) supplies channel metadata and the requested contour paths. The server caches the most recently decoded cube for the channel list, contours and automatic fit. Replacing or modifying the file invalidates its cache entry.
- `POST /api/smart-refra` accepts a single product's file names, reference mode (`csv` or `disk`), maximum span and optional maximum gap in seconds. Each newline-delimited JSON event carries progress, an optional estimate, or a terminal error. Disk mode scans for anchors before estimating the series. Only complete runs appear in the UI. Cancelling aborts the stream.
- `POST /api/smart-refra/commit` appends the reviewed rows in one CSV write. The client includes the original CSV anchors for validation. A changed anchor, stale observation time or newly occupied timestamp returns HTTP 409. Header updates remain separate.
- P0 ranges from −2e19 to 2e19 arcsec Hz² per axis. P1 ranges from −3000 to 3000 arcsec. Rendering subtracts the apparent displacement from each point. Only Commit saves working values to disk.

## Production bundle

```bash
npm run lint
npm run build
```

Keep the rebuilt `dist/` directory with source changes. The Python backend serves it directly so end users can run the app without Node.js.

## Browser regression check

With the Python backend running, use a separate Playwright CLI browser from the repository root. The test opens a tab with synthetic API responses and checks Smart-refra preview and range selection, comparisons with saved corrections, peak brightness, range cursor dragging and keyboard steps, channel selection, fractional timestamps, mixed-date tables, timeline navigation, contour zoom and pan, solar image registration, interpolation, late auto-fit results and folder changes.

```bash
npx --yes --package @playwright/cli playwright-cli -s=refra-test open http://127.0.0.1:8989
npx --yes --package @playwright/cli playwright-cli -s=refra-test run-code --filename=scripts_test/browser_checks.js
npx --yes --package @playwright/cli playwright-cli -s=refra-test close
```
