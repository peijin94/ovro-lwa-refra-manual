import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { format, scaleLinear } from 'd3'
import { frequencyColor } from '../frequency'
import type { ChannelMeta, ChannelRange } from '../types'

type Props = {
  channels: ChannelMeta[]
  range: ChannelRange
  onChange: (range: ChannelRange) => void
}

type Edge = keyof ChannelRange
type Drag = { id: number; edge: Edge; index: number; offset: number }
const top = 14, bottom = 102, left = 50
const tickLabel = format('.3~g')
const peakLabel = format('.4~g')
const mhz = (ch: ChannelMeta) => ch.freqHz / 1e6

export function ChannelRangePlot({ channels, range, onChange }: Props) {
  const plot = useRef<SVGSVGElement>(null)
  const [width, setWidth] = useState(328)
  const [drag, setDrag] = useState<Drag | null>(null)
  const [hover, setHover] = useState<number | null>(null)
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    observer.observe(plot.current!)
    return () => observer.disconnect()
  }, [])

  // Use the original channel order even for uneven or reversed frequency grids.
  const last = channels.length - 1
  const right = width - 20
  const x = scaleLinear([0, last], [left, right]).clamp(true)
  const ticks = Math.max(1, Math.min(last + 1, 5, Math.floor((right - left) / 46) + 1))
  const indices = Array.from({ length: ticks }, (_, i) => Math.round(i * last / Math.max(1, ticks - 1)))
  const peaks = channels.map(ch => ch.peakTbK == null ? null : ch.peakTbK / 1e6)
  const values = peaks.filter(v => v !== null)
  const min = Math.min(0, ...values), max = Math.max(0, ...values)
  const y = scaleLinear([min, max === min ? 1 : max], [bottom, top]).nice(3)
  const selected = drag ? { ...range, [drag.edge]: drag.index } : range
  const { start, end } = selected
  const probe = drag?.index ?? hover
  const color = (i: number) => frequencyColor(mhz(channels[i]))
  const freq = (i: number) => mhz(channels[i]).toFixed(2)
  const bounds = (edge: Edge) => edge === 'start' ? [0, range.end] : [range.start, last]
  const clamp = (edge: Edge, i: number) => {
    const [lo, hi] = bounds(edge)
    return Math.max(lo, Math.min(hi, i))
  }

  function pick(event: PointerEvent<SVGSVGElement>, offset = 0) {
    return Math.round(x.invert(event.clientX - event.currentTarget.getBoundingClientRect().left - offset))
  }

  function begin(event: PointerEvent<SVGSVGElement>) {
    if (event.button !== 0 || !event.isPrimary || drag) return
    const px = event.clientX - event.currentTarget.getBoundingClientRect().left
    const explicit = (event.target as Element).closest('[role="slider"]')?.getAttribute('data-edge')
    const nearest = px <= (x(start) + x(end)) / 2 ? 'start' : 'end'
    const edge = explicit === 'start' || explicit === 'end' ? explicit : nearest
    const offset = explicit ? px - x(range[edge]) : 0
    event.currentTarget.setPointerCapture(event.pointerId)
    setHover(null)
    setDrag({ id: event.pointerId, edge, offset, index: clamp(edge, pick(event, offset)) })
  }

  function update(event: PointerEvent<SVGSVGElement>, finish = false) {
    if (!drag) {
      if (!finish) setHover(pick(event))
      return
    }
    if (event.pointerId !== drag.id) return
    const index = clamp(drag.edge, pick(event, drag.offset))
    // Preview locally so a drag only requests contours once, on release.
    if (finish) {
      setDrag(null)
      if (index !== range[drag.edge]) onChange({ ...range, [drag.edge]: index })
    } else if (index !== drag.index) setDrag({ ...drag, index })
  }

  function keyDown(event: KeyboardEvent<SVGGElement>, edge: Edge) {
    const [lo, hi] = bounds(edge)
    const i = range[edge]
    const keys: Record<string, number> = {
      ArrowLeft: i - 1, ArrowDown: i - 1, ArrowRight: i + 1, ArrowUp: i + 1,
      PageDown: i - 10, PageUp: i + 10, Home: lo, End: hi,
    }
    if (!Object.hasOwn(keys, event.key)) return
    event.preventDefault()
    event.stopPropagation() // Arrow keys usually switch frames.
    const index = clamp(edge, keys[event.key])
    if (!drag && i !== index) onChange({ ...range, [edge]: index })
  }

  function cursor(edge: Edge) {
    const index = selected[edge]
    const grip = edge === 'start' ? top : bottom
    const [lo, hi] = bounds(edge)
    return (
      <g className="channel-cursor" data-edge={edge} transform={`translate(${x(index)},0)`}
        tabIndex={0} role="slider" aria-label={`Channel range ${edge}`}
        aria-valuemin={lo} aria-valuemax={hi} aria-valuenow={index}
        aria-valuetext={`Channel ${index}, ${freq(index)} MHz`}
        onKeyDown={event => keyDown(event, edge)}>
        <line y1={top} y2={bottom} stroke="currentColor" strokeWidth={1.5} pointerEvents="none" />
        <rect x={-12} y={grip - 12} width={24} height={24} fill="transparent" />
        <rect x={-7} y={grip - 6} width={14} height={12} rx={3} fill="currentColor" />
        <path d={`M-2,${grip - 3}v6 M2,${grip - 3}v6`} stroke="#0c2736" strokeWidth={1.5} />
      </g>
    )
  }

  return (
    <div className="channel-range" role="group" aria-label="Channel range">
      <div className="channel-summary">
        <span>Channel range</span>
        <strong>{start}–{end} <span>·</span> {freq(start)}–{freq(end)} MHz</strong>
      </div>
      <div className="channel-chart">
        <div className="channel-summary">
          <span>Peak T<sub>b</sub>{probe === null && ' (MK)'}</span>
          {probe !== null && <strong>Ch {probe} · {freq(probe)} MHz · {peaks[probe] == null
            ? 'No data' : peakLabel(peaks[probe]) + ' MK'}</strong>}
        </div>
        <svg ref={plot} width="100%" height={144}
          onPointerDown={begin} onPointerMove={event => update(event)} onPointerUp={event => update(event, true)}
          onPointerLeave={() => setHover(null)} onLostPointerCapture={() => setDrag(null)}>
          <desc>Drag either cursor or click to move the nearest one. Arrow keys step by one channel.</desc>
          <rect x={x(start)} y={top} width={x(end) - x(start)} height={bottom - top} fill="#102439" />
          <g textAnchor="end">
            {y.ticks(3).map(v => (
              <g key={v} transform={`translate(0,${y(v)})`}>
                <line x1={left} x2={right} stroke="#334155" />
                <text x={left - 7} y={4}>{tickLabel(v)}</text>
              </g>
            ))}
            <text x={left - 20} y={bottom + 20}>Ch</text>
            <text x={left - 20} y={bottom + 35}>MHz</text>
          </g>
          {indices.map(i => (
            <g key={i} transform={`translate(${x(i)},0)`} textAnchor="middle">
              <line y1={top} y2={bottom} stroke="#334155" strokeDasharray="2,4" />
              <text y={bottom + 20}>{i}</text>
              <text y={bottom + 35}>{mhz(channels[i]).toFixed(1)}</text>
            </g>
          ))}
          {peaks.map((v, i) => {
            if (v === null) return null
            const prev = peaks[i - 1]
            return (
              <g key={i} opacity={i < start || i > end ? 0.45 : 1}>
                {prev != null && <line x1={x(i - 1)} x2={x(i)} y1={y(prev)} y2={y(v)}
                  stroke={color(i)} strokeWidth={1.8} strokeLinecap="round" pointerEvents="none" />}
                <circle data-channel={i} cx={x(i)} cy={y(v)} r={last < 32 ? 2.5 : 1.2} fill={color(i)} />
              </g>
            )
          })}
          {!values.length && <text x={(left + right) / 2} y={60} textAnchor="middle">No finite peaks</text>}
          {probe !== null && peaks[probe] != null &&
            <circle cx={x(probe)} cy={y(peaks[probe])} r={4} fill={color(probe)} stroke="white" pointerEvents="none" />}
          {cursor('start')}
          {cursor('end')}
        </svg>
      </div>
    </div>
  )
}
