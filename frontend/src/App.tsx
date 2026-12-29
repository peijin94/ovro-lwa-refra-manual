import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createApi, rememberPaths, storedPaths } from './api'
import type { Api, ParamSeriesRow, Paths, SmartRow, Workspace } from './api'
import type { ChannelMeta, ChannelRange, MultiChannelData, Params } from './types'
import { interpolateSeries } from './interp'
import type { InterpMethod } from './interp'
import { inRange, makeTimeline, originMillis, relativeMillis, timeWindow } from './time'
import type { TimeRange } from './time'
import { ContourPanel } from './components/ContourPanel'
import { ControlPadPanel } from './components/ControlPadPanel'
import { CsvBrowser } from './components/CsvBrowser'
import { FilePanel } from './components/FilePanel'
import { SettingsPanel } from './components/SettingsPanel'
import { SmartPanel } from './components/SmartPanel'
import { ParamPlots } from './components/ParamPlots'
import { TimelinePanel } from './components/TimelinePanel'
import './App.css'

const EMPTY_DATA: MultiChannelData = {
  channels: [],
  contours: [],
  spatialExtent: { xMin: 0, xMax: 0, yMin: 0, yMax: 0 },
}
const DEFAULT_PARAMS: Params = { px0: 0, py0: 0, px1: 0, py1: 0 }

function frameParams(rows: ParamSeriesRow[], time: string | null, method: InterpMethod | null): Params {
  if (!time) return DEFAULT_PARAMS
  const row = rows.find((item) => item.Time === time)
  if (row) return { px0: row.px0, py0: row.py0, px1: row.px1, py1: row.py1 }
  if (!method) return DEFAULT_PARAMS
  const origin = originMillis(time)
  const epoch = relativeMillis(time, origin)
  const result = { ...DEFAULT_PARAMS }
  for (const key of ['px0', 'py0', 'px1', 'py1'] as const) {
    const points = rows.map((item) => ({ t: relativeMillis(item.Time, origin), v: item[key] }))
    const v = interpolateSeries(points, epoch, method)
    if (v === null || !Number.isFinite(v)) return DEFAULT_PARAMS
    result[key] = v
  }
  return result
}

function App() {
  const [workspace, setWorkspace] = useState<Workspace>({
    dataRoot: '', outputFile: '', files: [], rows: [],
  })
  const { dataRoot: appliedDataRoot, outputFile, files: fileTimes, rows: paramSeries } = workspace
  const api = useMemo(() => createApi({ dataRoot: appliedDataRoot, outputFile }), [appliedDataRoot, outputFile])
  const [dataRoot, setDataRoot] = useState('')
  const [selectedFile, setSelectedFile] = useState<string | null>(null)
  const [zoom, setZoom] = useState<TimeRange | null>(null)
  const [busy, setBusy] = useState(true)
  const [csvBrowserOpen, setCsvBrowserOpen] = useState(false)
  const [autoRunning, setAutoRunning] = useState(false)
  const [smartRunning, setSmartRunning] = useState(false)
  const [smartRows, setSmartRows] = useState<SmartRow[]>([])
  const [preview, setPreview] = useState(true)
  const [compareSaved, setCompareSaved] = useState(false)
  const autoRequest = useRef<AbortController | null>(null)
  const [interpOn, setInterpOn] = useState(false)
  const [interpMethod, setInterpMethod] = useState<InterpMethod>('linear')
  const [working, setWorking] = useState<Params | null>(null)
  const [contourValue, setContourValue] = useState(2e5)
  const [valuePowerIndex, setValuePowerIndex] = useState(-0.1)
  const [{ range: channelRange }, setChannels] = useState<{
    count: number; range: ChannelRange
  }>({ count: 0, range: { start: 0, end: 0 } })
  const [channelCadence, setChannelCadence] = useState(5)
  const [drawSun, setDrawSun] = useState(true)
  const [snrFilter, setSnrFilter] = useState(true)
  const [catalog, setCatalog] = useState<{ api: Api; file: string; channels: ChannelMeta[] } | null>(null)
  const channelCatalog = catalog?.api === api && catalog.file === selectedFile ? catalog.channels : EMPTY_DATA.channels
  const [contourData, setContourData] = useState(EMPTY_DATA)

  const availableFiles = useMemo(() => fileTimes.map((file) => file.name), [fileTimes])
  const timeline = useMemo(() => makeTimeline(fileTimes, paramSeries), [fileTimes, paramSeries])
  const view = zoom ? timeWindow(timeline, zoom.start, zoom.end - zoom.start) : timeline
  // Keep interpolation independent of zoom. A fit from another observing date
  // in the same CSV must not become a spline knot or a clamped endpoint.
  const fits = useMemo(() => {
    const dates = new Set(timeline.items.map(item => item.time.slice(0, 10)))
    return dates.size ? paramSeries.filter(row => dates.has(row.Time.slice(0, 10))) : paramSeries
  }, [timeline, paramSeries])
  const committedTimes = useMemo(() => new Set(fits.map(row => row.Time)), [fits])
  const currentIndex = selectedFile ? availableFiles.indexOf(selectedFile) : -1
  const currentTime = fileTimes[currentIndex]?.time ?? null
  const hasPrevFile = currentIndex > 0
  const hasNextFile = currentIndex >= 0 && currentIndex < availableFiles.length - 1
  const visible = useMemo(() => new Set(timeline.items.filter(f => inRange(f.t, view)).map(f => f.name)), [timeline, view])
  const proposed = useMemo(() => new Map(smartRows.flatMap(row =>
    row.params && row.status !== 'manual' ? [[row.filename, row.params] as const] : [])), [smartRows])
  const candidate = selectedFile && currentTime && (compareSaved || !committedTimes.has(currentTime)) && preview
    ? proposed.get(selectedFile) : undefined
  const params = working ?? candidate ?? frameParams(fits, currentTime, interpOn ? interpMethod : null)

  const cancelAuto = useCallback(() => {
    autoRequest.current?.abort()
    autoRequest.current = null
    setAutoRunning(false)
  }, [])

  const selectFile = useCallback((name: string | null) => {
    cancelAuto()
    setCompareSaved(false)
    setWorking(null)
    setSelectedFile(name)
    const item = timeline.items.find(f => f.name === name)
    if (item) setZoom(prev => {
      if (!prev || inRange(item.t, prev)) return prev
      const span = prev.end - prev.start
      return timeWindow(timeline, item.t - span / 2, span)
    })
  }, [cancelAuto, timeline])

  useEffect(() => {
    const controller = new AbortController()
    const saved = storedPaths()
    const load = async () => {
      try {
        const initial = await createApi(saved).workspace(controller.signal)
        if (controller.signal.aborted) return
        setWorkspace(initial)
        setDataRoot(initial.dataRoot)
        setSelectedFile(initial.files[0]?.name ?? null)
      } catch (err) {
        if (controller.signal.aborted) return
        rememberPaths({ dataRoot: '', outputFile: '' })
        window.alert(`Could not load the workspace. Reload to retry with server defaults. ${err}`)
      } finally {
        if (!controller.signal.aborted) setBusy(false)
      }
    }
    void load()
    return () => {
      controller.abort()
      autoRequest.current?.abort()
    }
  }, [])

  // The API is bound to the directory and CSV. Even an identical basename
  // must load a fresh catalog when the user changes the data directory.
  useEffect(() => {
    setCatalog(null)
    setContourData(EMPTY_DATA)
    if (!selectedFile) return
    const controller = new AbortController()
    const { signal } = controller
    api.channels(selectedFile, signal).then(({ channels }) => {
      if (signal.aborted) return
      setCatalog({ api, file: selectedFile, channels })
      // Ignore the temporarily empty catalog while switching frames.
      const count = channels.length
      setChannels(prev => prev.count === count ? prev : {
        count, range: { start: Math.floor(0.2 * count), end: Math.max(0, count - 1) },
      })
    }).catch((err) => {
      if (!signal.aborted) window.alert(`Failed to load channels. ${err}`)
    })
    return () => controller.abort()
  }, [api, selectedFile])

  useEffect(() => {
    setContourData(EMPTY_DATA)
    if (!selectedFile || !channelCatalog.length) return
    const indices = channelCatalog
      .filter((ch) => ch.index >= channelRange.start && ch.index <= channelRange.end)
      .filter((ch) => !snrFilter || (ch.snr ?? 0) > 10)
      .filter((_, i) => i % channelCadence === 0)
      .map((ch) => ch.index)
    if (!indices.length) return
    const controller = new AbortController()
    const { signal } = controller
    api.contours(selectedFile, contourValue, valuePowerIndex, indices, signal).then((data) => {
      if (!signal.aborted) setContourData(data)
    }).catch((err) => {
      if (!signal.aborted) window.alert(`Failed to load contours. ${err}`)
    })
    return () => controller.abort()
  }, [api, selectedFile, channelCatalog, contourValue, valuePowerIndex, channelRange, channelCadence, snrFilter])

  const switchWorkspace = async (paths: Paths) => {
    if (busy) return
    cancelAuto()
    setBusy(true)
    try {
      const next = await createApi(paths).workspace()
      rememberPaths(next)
      setWorkspace(next)
      setSmartRows([])
      setSmartRunning(false)
      setDataRoot(next.dataRoot)
      const keepFile = next.dataRoot === appliedDataRoot && next.files.some((f) => f.name === selectedFile)
      selectFile(keepFile ? selectedFile : next.files[0]?.name ?? null)
      if (!keepFile) setZoom(null)
      if (next.outputFile !== outputFile && !next.rows.length) {
        window.alert('Selected CSV has no valid px0/py0 points to load.')
      }
    } catch (err) {
      setDataRoot(appliedDataRoot)
      window.alert(`Could not switch workspace. ${err}`)
    } finally {
      setBusy(false)
    }
  }

  const changeInterpolation = (on: boolean, method: InterpMethod) => {
    cancelAuto()
    setInterpOn(on)
    setInterpMethod(method)
    if (on && currentTime && !committedTimes.has(currentTime)) setWorking(null)
    if (!on && !candidate) setWorking(params)
  }

  const handleApplyDataRoot = () => {
    const next = dataRoot.trim()
    if (next && next !== appliedDataRoot) void switchWorkspace({ dataRoot: next, outputFile })
  }

  const handlePickCsvFile = (path: string) => {
    setCsvBrowserOpen(false)
    void switchWorkspace({ dataRoot: appliedDataRoot, outputFile: path })
  }

  const handleAutoFit = async () => {
    if (!selectedFile || autoRequest.current) return
    const controller = new AbortController()
    autoRequest.current = controller
    setAutoRunning(true)
    try {
      const result = await api.autoFit(selectedFile, controller.signal)
      if (controller.signal.aborted) return
      const { px0, py0, px1, py1 } = result
      if (px0 === null || py0 === null || px1 === null || py1 === null) {
        window.alert(`Auto fit failed. Only ${result.nUsed} channels passed filters (need ${result.nRequired}).`)
        return
      }
      setWorking({ px0, py0, px1, py1 })
    } catch (err) {
      if (!controller.signal.aborted) window.alert(`Auto fit failed. ${err}`)
    } finally {
      if (autoRequest.current === controller) cancelAuto()
    }
  }

  const writeAndRefresh = async (write: () => Promise<string | void>) => {
    if (busy) return
    cancelAuto()
    setBusy(true)
    let written = false
    try {
      const message = await write()
      written = true
      setWorkspace(await api.workspace())
      if (message) window.alert(message)
    } catch (err) {
      window.alert(written ? `Saved. Refresh failed. ${err}` : String(err))
    } finally {
      setBusy(false)
    }
  }

  const handleCommit = () => {
    if (!selectedFile) return
    if (compareSaved && !window.confirm('Replace the saved correction for this frame with the displayed values?')) return
    void writeAndRefresh(async () => {
      await api.commit(selectedFile, params)
      if (smartRows.some(row => row.time === currentTime && row.status === 'manual')) setSmartRows([])
      setCompareSaved(false)
      setWorking(null)
    })
  }

  const handleUncommit = () => {
    if (!selectedFile || !window.confirm(`Remove the committed row for ${selectedFile}?`)) return
    void writeAndRefresh(async () => {
      await api.uncommit(selectedFile)
      setSmartRows([])
      setCompareSaved(false)
      setWorking(interpOn ? null : params)
    })
  }

  const handleSmartSave = (rows: SmartRow[]) => {
    const count = rows.filter(row => row.status.startsWith('linear_')).length
    const fallback = count ? `\n${count} of ${rows.length} use linear interpolation.` : ''
    if (!window.confirm(`Add ${rows.length} new Smart-refra rows to ${outputFile}?${fallback}\nExisting rows and HDF headers will stay unchanged.`)) return
    void writeAndRefresh(async () => {
      await api.commitSmart(rows, smartRows.filter(row => row.status === 'manual'))
      setSmartRows([])
      setCompareSaved(false)
    })
  }

  const handleUpdateHeader = () => {
    if (!selectedFile) return
    void writeAndRefresh(async () => {
      const { time } = await api.updateHeader(selectedFile)
      return `Header updated for ${time}.`
    })
  }

  const handleUpdateAllHeaders = () => {
    void writeAndRefresh(async () => {
      const { updated, skipped } = await api.updateAllHeaders()
      return `Updated ${updated.length} header(s)` +
        (skipped.length > 0 ? `, skipped ${skipped.length} (no CSV row).` : '.')
    })
  }

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (busy || csvBrowserOpen || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return
      const target = event.target as HTMLElement | null
      if (target?.matches('input, textarea, select') || target?.isContentEditable) return
      const next = currentIndex + (event.key === 'ArrowLeft' ? -1 : 1)
      if (availableFiles[next]) selectFile(availableFiles[next])
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [busy, csvBrowserOpen, currentIndex, availableFiles, selectFile])

  return (
    <div className="app-root">
      <div className="app-main" inert={busy} aria-busy={busy}>
        <div className="col-left">
          <ControlPadPanel
            params={params}
            onChangeParams={(next) => {
              cancelAuto()
              setWorking(next)
            }}
            onCommit={handleCommit}
            onAuto={handleAutoFit}
            autoRunning={autoRunning}
            smartRunning={smartRunning}
            onUncommit={handleUncommit}
            selectedFile={selectedFile}
            observationTime={currentTime}
            hasPrevFile={hasPrevFile}
            hasNextFile={hasNextFile}
            onPrevFile={() => selectFile(availableFiles[currentIndex - 1])}
            onNextFile={() => selectFile(availableFiles[currentIndex + 1])}
          >
            <SmartPanel key={JSON.stringify([appliedDataRoot, outputFile])}
              api={api} files={fileTimes} selected={fileTimes[currentIndex]}
              visible={visible} committed={committedTimes} results={smartRows}
              preview={preview} edited={working !== null} compareSaved={compareSaved}
              onPreview={show => { setPreview(show); setCompareSaved(false) }}
              onCompare={() => { setPreview(true); setCompareSaved(!compareSaved) }}
              onReset={() => { cancelAuto(); setWorking(null); setPreview(true) }}
              onRunning={active => { if (active) cancelAuto(); setSmartRunning(active) }}
              onResults={rows => { setSmartRows(rows); setPreview(true); setCompareSaved(false) }}
              onSave={handleSmartSave} onSelect={selectFile}
            />
          </ControlPadPanel>
          <div className="panel header-panel">
            <div className="panel-title">Headers</div>
            <div className="header-buttons">
              <button
                type="button"
                className="load-data-button"
                onClick={handleUpdateHeader}
                disabled={!currentTime}
              >
                Update header
              </button>
              <button type="button" className="load-data-button" onClick={handleUpdateAllHeaders} disabled={!fileTimes.length}>
                Update all headers
              </button>
            </div>
          </div>
          <SettingsPanel
            contourValue={contourValue}
            onChangeContourValue={setContourValue}
            valuePowerIndex={valuePowerIndex}
            onChangeValuePowerIndex={setValuePowerIndex}
            channelRange={channelRange}
            onChangeChannelRange={range => setChannels(prev => ({ ...prev, range }))}
            channelCadence={channelCadence}
            onChangeChannelCadence={setChannelCadence}
            channels={channelCatalog}
            drawSun={drawSun}
            onChangeDrawSun={setDrawSun}
            snrFilter={snrFilter}
            onChangeSnrFilter={setSnrFilter}
          />
        </div>
        <div className="col-mid">
          <ContourPanel api={api} selectedFile={selectedFile}
            data={channelCatalog.length ? contourData : EMPTY_DATA} params={params} drawSun={drawSun} />
          <TimelinePanel
            timeline={timeline}
            view={view}
            onViewChange={setZoom}
            selectedFile={selectedFile}
            committedTimes={committedTimes}
            proposed={proposed}
            onSelectFile={selectFile}
          />
        </div>
        <div className="col-right">
          <FilePanel
            dataRoot={dataRoot}
            availableFiles={availableFiles}
            selectedFile={selectedFile}
            onChangeSelectedFile={selectFile}
            onChangeDataRootValue={setDataRoot}
            onApplyDataRoot={handleApplyDataRoot}
            outputFile={outputFile}
            onSelectCsv={() => setCsvBrowserOpen(true)}
          />
          <ParamPlots
            series={fits}
            proposed={proposed}
            excludedDates={paramSeries.length - fits.length}
            timeline={timeline}
            view={view}
            selectedFile={selectedFile}
            current={params}
            interpOn={interpOn}
            onToggleInterp={(on) => changeInterpolation(on, interpMethod)}
            interpMethod={interpMethod}
            onMethodChange={(method) => changeInterpolation(interpOn, method)}
          />
        </div>
      </div>
      {csvBrowserOpen && (
        <CsvBrowser api={api} onClose={() => setCsvBrowserOpen(false)} onSelect={handlePickCsvFile} />
      )}
    </div>
  )
}

export default App
