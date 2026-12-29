import { useEffect, useRef, useState } from 'react'
import type { Api, FileTimeInfo, SmartOptions, SmartRow } from '../api'

const labels: Record<SmartRow['status'], string> = {
  manual: 'CSV anchor',
  disk: 'Disk fit',
  tracked: 'Tracked',
  linear_disagreement: 'Linear · motion uncertain',
  linear_support: 'Linear · limited bands',
  linear_grid: 'Linear · grid changed',
  gap: 'Skipped · gap too long',
  unbracketed: 'Skipped · missing anchors',
}

function download(rows: SmartRow[], quality: boolean) {
  const lines = quality
    ? ['Time,status,bands,weight,departure_arcsec,scatter_arcsec,closure_arcsec,split_arcsec',
      ...rows.map(r => [r.time, r.status, r.channels, r.weight, r.departure, r.scatter, r.closure, r.split].join(','))]
    : ['Time,px0,px1,py0,py1', ...rows.flatMap(({ params: p }) =>
      p ? [[p.Time, p.px0, p.px1, p.py0, p.py1].join(',')] : [])]
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([lines.join('\r\n') + '\r\n'], { type: 'text/csv' }))
  link.download = 'smart-refra-' + rows[0].time.slice(0, 10) + (quality ? '-quality' : '') + '.csv'
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

type Props = {
  api: Api
  files: FileTimeInfo[]
  selected: FileTimeInfo | undefined
  visible: Set<string>
  committed: Set<string>
  results: SmartRow[]
  preview: boolean
  edited: boolean
  compareSaved: boolean
  onCompare: () => void
  onPreview: (show: boolean) => void
  onResults: (rows: SmartRow[]) => void
  onRunning: (active: boolean) => void
  onSave: (rows: SmartRow[]) => void
  onSelect: (name: string) => void
  onReset: () => void
}

export function SmartPanel({ api, files, selected, visible, committed, results, preview, edited,
  compareSaved, onCompare, onPreview, onResults, onRunning, onSave, onSelect, onReset }: Props) {
  const [mode, setMode] = useState<SmartOptions['mode'] | null>(null)
  const [full, setFull] = useState(false)
  const [span, setSpan] = useState('20')
  const [gap, setGap] = useState('')
  const [progress, setProgress] = useState<{ done: number; total: number; scan: number } | null>(null)
  const [error, setError] = useState('')
  const request = useRef<AbortController | null>(null)
  useEffect(() => () => request.current?.abort(), [])
  const product = selected?.smartProduct
  const series = files.filter(f => product && f.smartProduct === product && f.time && (full || visible.has(f.name)))
  const anchors = series.filter(f => committed.has(f.time!)).length
  const source = mode ?? (anchors >= 2 && anchors < series.length ? 'csv' : 'disk')
  const current = results.find(row => row.filename === selected?.name)
  const pending = results.filter(r => r.params && r.status !== 'manual' && !committed.has(r.time))
  const skipped = results.filter(r => !r.params).length
  const counts = [
    [results.filter(r => r.status === 'manual').length, 'CSV'],
    [results.filter(r => r.status === 'disk').length, 'disk'],
    [results.filter(r => r.status === 'tracked').length, 'tracked'],
    [results.filter(r => r.status.startsWith('linear_')).length, 'linear'],
  ].filter(([count]) => count).map(([count, name]) => `${count} ${name}`).join(' · ')
  const ready = !!current && pending.includes(current)
  const savedFit = current?.params && current.status !== 'manual' && committed.has(current.time)
  const invalid = !series.length ? 'Select Level 1 Stokes I frames in the timeline.'
    : source === 'csv' && anchors < 2 ? 'Include at least two committed anchors.'
    : source === 'csv' && anchors === series.length ? 'Every frame already has an anchor.'
    : +span <= 0 || (gap !== '' && +gap <= 0) ? 'Enter positive time limits.' : ''

  async function run() {
    if (request.current || invalid) return
    const controller = new AbortController()
    request.current = controller
    const { signal } = controller
    setError('')
    const scan = source === 'disk' ? series.length : 0
    setProgress({ done: 0, total: series.length + scan, scan })
    onRunning(true)
    try {
      const rows = await api.smartRefra({
        files: series.map(f => f.name), mode: source, maxSpan: +span * 60, maxGap: gap ? +gap : null,
      }, signal, (done, total) => {
        if (!signal.aborted) setProgress({ done, total, scan })
      })
      if (!signal.aborted) onResults(rows)
    } catch (err) {
      if (!signal.aborted) setError(err instanceof Error ? err.message : String(err))
    } finally {
      if (request.current === controller && !signal.aborted) finish()
    }
  }

  function finish() {
    request.current?.abort()
    request.current = null
    setProgress(null)
    onRunning(false)
  }

  const next = pending.find(r => current && r.time > current.time) ?? pending[0]
  return (
    <details className="smart-panel">
      <summary>
        <svg viewBox="0 0 20 16" width="20" height="16" aria-hidden="true">
          <path d="M2 12 7 5l6 5 5-7" fill="none" stroke="currentColor" strokeWidth="1.6" />
          {[[2,12],[7,5],[13,10],[18,3]].map(([x,y]) => <circle key={x} cx={x} cy={y} r="2" fill="currentColor" />)}
        </svg>
        Smart-refra
        <span>{progress ? Math.floor(100 * progress.done / progress.total) + '%'
          : results.length ? pending.length + ' new' : 'Time series'}</span>
      </summary>
      {progress ? (
        <div className="smart-body">
          <div className="smart-line" role="status">
            {progress.done < progress.scan ? 'Finding disk anchors' : 'Estimating shifts'}
            <button type="button" onClick={finish}>Cancel</button>
          </div>
          <progress value={progress.done} max={progress.total} />
        </div>
      ) : results.length ? (
        <div className="smart-body">
          <div className="smart-line">
            <label><input type="checkbox" checked={preview} onChange={e => onPreview(e.target.checked)} /> Preview</label>
            <span>{results.length} frames · {skipped} skipped</span>
          </div>
          {counts && <div>{counts}</div>}
          <div className="smart-current" role="status">
            <div className="smart-line">
              <strong>{current ? labels[current.status] : 'Outside run'}</strong>
              {ready && edited && <button type="button" onClick={onReset}>Use proposal</button>}
              {savedFit && !edited && <button type="button" onClick={onCompare}>
                {compareSaved ? 'Show saved' : 'Show fit'}
              </button>}
            </div>
            {current?.params && <div>
              50 MHz offset &nbsp; X {Math.round(current.params.px0 / 2.5e15 + current.params.px1)}″
              &nbsp; Y {Math.round(current.params.py0 / 2.5e15 + current.params.py1)}″
            </div>}
            {!!current?.channels && <div>
              {current.channels} bands · {Math.round(current.weight*100)}% track weight
              {current.scatter !== null && ' · ' + Math.round(current.scatter) + '″ scatter'}
            </div>}
            {edited && (ready || savedFit) && <div>Showing your edit</div>}
          </div>
          {!results.some(r => r.params) && <div>No usable reference. Try a wider interval or commit two anchors.</div>}
          {!!pending.length && <div className="smart-line">
            <button type="button" onClick={() => onSelect(next.filename)}>Next proposal</button>
            <button type="button" className="smart-primary" disabled={ready && edited}
              title={ready && edited ? 'Commit your edit or use the proposal first' : 'Add only uncommitted proposals to the selected CSV'}
              onClick={() => onSave(pending)}>Save {pending.length} new</button>
          </div>}
          <div className="smart-line">
            <button type="button" disabled={skipped === results.length} title="Download the original run including anchors"
              onClick={() => download(results, false)}>CSV ↓</button>
            <button type="button" title="Download per-frame status and tracking diagnostics"
              onClick={() => download(results, true)}>Quality ↓</button>
            <button type="button" onClick={() => onResults([])}>Clear preview</button>
          </div>
        </div>
      ) : (
        <div className="smart-body">
          <div className="smart-line">
            <select aria-label="Smart-refra reference" value={source} onChange={e => setMode(e.target.value as SmartOptions['mode'])}>
              <option value="disk">Auto disk</option>
              <option value="csv">CSV anchors ({anchors})</option>
            </select>
            <select aria-label="Smart-refra range" value={full ? 'all' : 'view'} onChange={e => setFull(e.target.value === 'all')}>
              <option value="view">Timeline view</option>
              <option value="all">Full series</option>
            </select>
          </div>
          <div className="smart-line">
            <label>Span (min) <input type="number" min="0.01" step="any" value={span}
              title="Maximum time between bounding anchors" onChange={e => setSpan(e.target.value)} /></label>
            <label>Gap (s) <input type="number" min="0.01" step="any" placeholder="Auto" value={gap}
              title="Maximum gap between observations. Auto uses 60 s on dense runs." onChange={e => setGap(e.target.value)} /></label>
          </div>
          <div className="smart-line">
            <span>{series.length} {product?.toUpperCase()} frames</span>
            <button type="button" className="smart-primary" onClick={run} disabled={!!invalid}>Run preview</button>
          </div>
          <div>{invalid || 'Preview only. Committed rows stay unchanged.'}</div>
          {error && <div role="alert">{error}</div>}
        </div>
      )}
    </details>
  )
}
