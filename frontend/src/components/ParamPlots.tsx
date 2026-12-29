import { useMemo } from 'react'
import type { ParamSeriesRow } from '../api'
import type { Params } from '../types'
import { formatUtc, inRange, position, relativeMillis } from '../time'
import type { Timeline, TimeRange } from '../time'
import type { InterpMethod } from '../interp'

export type { InterpMethod }

type ParamPlotsProps = {
  /** Committed CSV rows (numeric params). */
  series: ParamSeriesRow[]
  proposed: ReadonlyMap<string, ParamSeriesRow>
  excludedDates: number
  timeline: Timeline
  view: TimeRange
  selectedFile: string | null
  /** Current (possibly uncommitted) working params. */
  current: Params
  interpOn: boolean
  onToggleInterp: (on: boolean) => void
  interpMethod: InterpMethod
  onMethodChange: (method: InterpMethod) => void
}

type Point = { t: number; v: number }

const PLOTS = [
  { key: 'px0', label: 'p0x' },
  { key: 'py0', label: 'p0y' },
  { key: 'px1', label: 'p1x' },
  { key: 'py1', label: 'p1y' },
] as const

function MiniPlot({
  label,
  origin,
  view,
  committed,
  proposed,
  header,
  current,
}: {
  label: string
  origin: number
  view: TimeRange
  committed: Point[]
  proposed: Point[]
  header: Point[]
  current: Point | null
}) {
  const W = 300
  const H = 118
  const padL = 52
  const padR = 8
  const padT = 9
  const padB = 20

  const all = [...committed, ...proposed, ...header, ...(current ? [current] : [])]
  const { start: t0, end: t1 } = view
  const vs = all.map(p => p.v)
  let v0 = vs.length ? Math.min(...vs) : 0
  let v1 = vs.length ? Math.max(...vs) : 0
  if (v1 === v0) {
    const d = Math.abs(v0) * 0.1 || 1
    v0 -= d
    v1 += d
  }

  const X = (t: number) => padL + position(t, view) * (W - padL - padR)
  const Y = (v: number) => padT + (1 - (v - v0) / (v1 - v0)) * (H - padT - padB)

  const fmtT = (t: number) => formatUtc(origin, t, t1 - t0)
  const fmtV = (v: number) => v === 0 ? '0' : v.toExponential(1).replace('e+', 'e')

  const line = committed
    .slice()
    .sort((a, b) => a.t - b.t)
    .map((p) => `${X(p.t).toFixed(1)},${Y(p.v).toFixed(1)}`)
    .join(' ')

  return (
    <div className="mini-plot">
      <div className="mini-plot-title">{label}</div>
      <svg viewBox={`0 0 ${W} ${H}`} className="mini-plot-svg">
        {vs.length ? (
          <g fill="#94a3b8" fontSize={9} textAnchor="end">
            {[v0, v1].map(v => (
              <g key={v}>
                <line x1={padL} x2={W - padR} y1={Y(v)} y2={Y(v)} stroke="#1e293b" />
                <text x={padL - 7} y={Y(v) + 3}>{fmtV(v)}</text>
              </g>
            ))}
            {current && (
              <line x1={X(current.t)} x2={X(current.t)} y1={padT} y2={H - padB}
                stroke="#22d3ee" strokeDasharray="3 3" opacity={0.5} />
            )}
          </g>
        ) : (
          <text x={W / 2} y={H / 2} textAnchor="middle" fill="#94a3b8" fontSize={10}>
            No values in view
          </text>
        )}
        {committed.length > 1 && (
          <polyline points={line} fill="none" stroke="#10b981" strokeWidth={1.5} opacity={0.7} />
        )}
        {header.map((p, i) => (
          <path
            key={`h${i}`}
            d={`M ${X(p.t).toFixed(1)} ${(Y(p.v) - 5).toFixed(1)} L ${(X(p.t) + 4.5).toFixed(1)} ${(Y(p.v) + 3).toFixed(1)} L ${(X(p.t) - 4.5).toFixed(1)} ${(Y(p.v) + 3).toFixed(1)} Z`}
            fill="#f59e0b"
          />
        ))}
        {proposed.map((p, i) => (
          <rect key={`p${i}`} x={X(p.t)-3} y={Y(p.v)-3} width="6" height="6" rx="1" fill="#bc9aff">
            <title>Smart-refra · {fmtT(p.t)} UTC · {p.v.toPrecision(6)}</title>
          </rect>
        ))}
        {committed.map((p, i) => (
          <circle key={`c${i}`} cx={X(p.t)} cy={Y(p.v)} r={3} fill="#10b981">
            <title>{fmtT(p.t)} UTC · {p.v.toPrecision(6)}</title>
          </circle>
        ))}
        {current && (
          <circle cx={X(current.t)} cy={Y(current.v)} r={4.5} fill="#22d3ee" stroke="#fff" strokeWidth={1} />
        )}
        <g fontSize={9} fill="#94a3b8">
          <text x={padL} y={H - 5}>{fmtT(t0)}</text>
          {t1 !== t0 && <text x={W - padR} y={H - 5} textAnchor="end">{fmtT(t1)}</text>}
        </g>
      </svg>
    </div>
  )
}

export function ParamPlots({
  series,
  proposed,
  excludedDates,
  timeline,
  view,
  selectedFile,
  current,
  interpOn,
  onToggleInterp,
  interpMethod,
  onMethodChange,
}: ParamPlotsProps) {
  const { origin, items } = timeline
  const committed = useMemo(() => series
    .map(row => ({ t: relativeMillis(row.Time, origin), row }))
    .filter(p => inRange(p.t, view)), [series, origin, view])
  const visible = items.filter(item => inRange(item.t, view))
  const selected = visible.find(item => item.name === selectedFile)

  return (
    <div className="panel param-plots-panel">
      <div className="fit-heading">
        <div className="panel-title">Fit series</div>
        {excludedDates > 0 && (
          <span title="Rows on other UTC dates are excluded from plots and interpolation. The CSV is unchanged.">
            {excludedDates} {excludedDates === 1 ? 'row' : 'rows'} from other dates
          </span>
        )}
      </div>
      {PLOTS.map(({ key, label }) => (
        <MiniPlot
          key={key}
          label={label}
          origin={origin}
          view={view}
          committed={committed.map(({ t, row }) => ({ t, v: row[key] }))}
          proposed={visible.flatMap(({ t, name }) => {
            const row = proposed.get(name)
            return row ? [{ t, v: row[key] }] : []
          })}
          header={visible.flatMap(({ t, params }) => {
            const v = params[key]
            return typeof v === 'number' && Number.isFinite(v) ? [{ t, v }] : []
          })}
          current={selected && Number.isFinite(current[key]) ? { t: selected.t, v: current[key] } : null}
        />
      ))}
      <div className="mini-plot-legend">
        {proposed.size > 0 && <span><i className="dot proposed" /> Smart-refra</span>}
        <span>
          <i className="dot committed" /> committed
        </span>
        <span>
          <i className="dot current" /> working
        </span>
        <span>
          <i className="tri header" /> header
        </span>
      </div>
      <div className="interp-controls">
        <label>
          <input
            type="checkbox"
            checked={interpOn}
            onChange={(e) => onToggleInterp(e.target.checked)}
            className="control-checkbox"
          />
          Interpolate
        </label>
        <select
          value={interpMethod}
          onChange={(e) => onMethodChange(e.target.value as InterpMethod)}
          disabled={!interpOn}
          title="Interpolation method"
        >
          <option value="linear">linear</option>
          <option value="last">last</option>
          <option value="spline">spline</option>
        </select>
      </div>
    </div>
  )
}
