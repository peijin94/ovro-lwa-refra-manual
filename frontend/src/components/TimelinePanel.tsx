import { useEffect, useEffectEvent, useRef, useState } from 'react'
import type { CSSProperties, PointerEvent } from 'react'
import { formatUtc, inRange, position, timeWindow } from '../time'
import type { Timeline, TimeRange } from '../time'

type TimelinePanelProps = {
  timeline: Timeline
  view: TimeRange
  onViewChange: (view: TimeRange | null) => void
  selectedFile: string | null
  committedTimes: Set<string>
  proposed: ReadonlyMap<string, unknown>
  onSelectFile: (filename: string) => void
}

export function TimelinePanel({
  timeline, view, onViewChange, selectedFile, committedTimes, proposed, onSelectFile,
}: TimelinePanelProps) {
  const { items, origin } = timeline
  const track = useRef<HTMLDivElement>(null)
  const drag = useRef<{ id: number; x: number; start: number; moved: boolean } | null>(null)
  const [width, setWidth] = useState(600)
  const full = timeline.end - timeline.start
  const span = view.end - view.start
  const travel = full - span
  const visible = items.filter(item => inRange(item.t, view))
  const selected = items.find(item => item.name === selectedFile)
  const offscreen = selected && !inRange(selected.t, view)
  const committedCount = items.filter(item => committedTimes.has(item.time)).length
  const format = (t: number) => formatUtc(origin, t, span)
  const labelWidth = format(view.start).length * 7 + 18
  const tickCount = !span ? 1 : Math.max(2, Math.min(5, Math.floor(width / labelWidth)))
  const zoom = span ? full / span : 1

  function zoomBy(factor: number, anchor = selected && !offscreen ? selected.t : view.start + span / 2) {
    const next = Math.min(full, Math.max(timeline.minSpan, span / factor))
    onViewChange(timeWindow(timeline, anchor - position(anchor, view) * next, next))
  }

  const wheel = useEffectEvent((event: WheelEvent) => {
    if (!full || !track.current) return
    const rect = track.current.getBoundingClientRect()
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? rect.width : 1
    const horizontal = Math.abs(event.deltaX) > Math.abs(event.deltaY)
    if (horizontal || event.shiftKey) {
      if (!travel) return
      event.preventDefault()
      const delta = horizontal ? event.deltaX : event.deltaY
      onViewChange(timeWindow(timeline, view.start + delta * unit * span / rect.width, span))
    } else {
      event.preventDefault()
      const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width))
      zoomBy(2 ** (-event.deltaY * unit / 240), view.start + fraction * span)
    }
  })

  useEffect(() => {
    const node = track.current
    if (!node) return
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    observer.observe(node)
    // React delegates passive wheel events. Only intercept scroll over this track.
    const onWheel = (event: WheelEvent) => wheel(event)
    node.addEventListener('wheel', onWheel, { passive: false })
    return () => {
      observer.disconnect()
      node.removeEventListener('wheel', onWheel)
    }
  }, [items.length])

  function move(event: PointerEvent<HTMLDivElement>) {
    const start = drag.current
    if (!start || event.pointerId !== start.id || !event.buttons) return
    const dx = event.clientX - start.x
    if (!start.moved) {
      if (Math.abs(dx) < 4) return
      // Capture on the track only after a real drag. A tap still clicks its frame.
      event.currentTarget.setPointerCapture(event.pointerId)
      start.moved = true
    }
    onViewChange(timeWindow(timeline, start.start - dx * span / width, span))
  }

  return (
    <div className="panel timeline-panel">
      <div className="timeline-heading">
        <div className="panel-title">Timeline</div>
        {full > 0 && (
          <div className="timeline-controls zoom-controls">
            {offscreen && <button type="button" onClick={() =>
              onViewChange(timeWindow(timeline, selected.t - span / 2, span))}>Locate frame</button>}
            <button type="button" aria-label="Zoom out" title="Zoom out" disabled={!travel}
              onClick={() => zoomBy(0.5)}>−</button>
            <span>{Number(zoom.toFixed(1))}×</span>
            <button type="button" aria-label="Zoom in" title="Zoom in" disabled={span <= timeline.minSpan}
              onClick={() => zoomBy(2)}>+</button>
            <button type="button" aria-label="Show full timeline" disabled={!travel}
              onClick={() => onViewChange(null)}>All</button>
          </div>
        )}
      </div>
      {!items.length ? (
        <div className="timeline-empty">No timestamped files</div>
      ) : (
        <>
          <div ref={track} className={`timeline-track${travel ? ' zoomed' : ''}`}
            title="Scroll to zoom · Drag or scroll horizontally to pan"
            onPointerDown={event => {
              if (travel && event.isPrimary && event.button === 0) {
                drag.current = { id: event.pointerId, x: event.clientX, start: view.start, moved: false }
              }
            }}
            onPointerMove={move}
            onPointerUp={() => { drag.current = null }}
            onPointerCancel={() => { drag.current = null }}
          >
            <div className="timeline-line" />
            {Array.from({ length: tickCount }, (_, i) => {
              const fraction = tickCount === 1 ? 0.5 : i / (tickCount - 1)
              return (
                <div key={i} className="timeline-tick" style={{ left: `${fraction * 100}%` }}>
                  <div className="timeline-tick-mark" />
                  <div className={`timeline-tick-label${fraction === 0 ? ' first' : fraction === 1 ? ' last' : ''}`}>
                    {format(fraction === 1 ? view.end : view.start + span * fraction)}
                  </div>
                </div>
              )
            })}
            {visible.map((item, i) => {
              const committed = committedTimes.has(item.time)
              const proposal = !committed && proposed.has(item.name)
              const active = item.name === selectedFile
              const gap = Math.min(item.t - (visible[i - 1]?.t ?? -Infinity),
                (visible[i + 1]?.t ?? Infinity) - item.t)
              const blockWidth = span ? Math.max(3, Math.min(16, gap * width / span - 1)) : 16
              return (
                <button
                  key={item.name}
                  type="button"
                  title={`${item.name} · ${item.time} UTC${committed ? ' (committed)' : proposal ? ' (Smart-refra)' : ''}`}
                  aria-current={active ? 'true' : undefined}
                  className={`timeline-block${committed ? ' committed' : proposal ? ' proposed' : ' pending'}${active ? ' selected' : ''}`}
                  style={{ left: `${position(item.t, view) * 100}%`, width: blockWidth }}
                  onClick={() => onSelectFile(item.name)}
                />
              )
            })}
          </div>
          {full > 0 && (
            <input type="range" className="timeline-position" aria-label="Timeline position"
              title="Slide to pan through the full observation"
              min={0} max={100} step="any" disabled={!travel}
              value={travel ? 100 * (view.start - timeline.start) / travel : 0}
              aria-valuetext={`${format(view.start)} – ${format(view.end)} UTC`}
              style={{ '--window-size': `${100 / zoom}%` } as CSSProperties}
              onChange={event => onViewChange(timeWindow(timeline,
                timeline.start + event.target.valueAsNumber / 100 * travel, span))}
            />
          )}
          <div className="timeline-meta">
            <span>{committedCount}/{items.length} committed</span>
            <span>{selectedFile ?? 'No file selected'}</span>
          </div>
        </>
      )}
    </div>
  )
}
