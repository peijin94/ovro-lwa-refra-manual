import type { FileTimeInfo, ParamSeriesRow } from './api'

/** Match by the full UTC string. Use relative times for plots and interpolation
 * so that adding a small fraction to a Unix timestamp cannot merge two frames. */
export function originMillis(time?: string | null): number {
  return time ? Date.parse(time.slice(0, 19) + 'Z') : 0
}

export function relativeMillis(time: string, origin: number): number {
  const fraction = time.slice(19)
  return originMillis(time) - origin + Number(fraction) * 1000
}

export function formatUtc(origin: number, elapsed: number, span: number): string {
  const seconds = Math.floor(elapsed / 1000)
  const utc = new Date(origin + seconds * 1000).toISOString()
  if (span >= 86400000) return utc.slice(0, 16).replace('T', ' ')
  const clock = utc.slice(11, 19)
  if (span >= 5000) return clock
  const digits = Math.min(9, Math.max(1, Math.ceil(Math.log10(5000 / span))))
  const fraction = Math.round((elapsed / 1000 - seconds) * 10 ** digits)
  if (fraction === 10 ** digits) {
    return formatUtc(origin, (seconds + 1) * 1000, span)
  }
  return clock + '.' + String(fraction).padStart(digits, '0')
}

export type TimeRange = { start: number; end: number }

/** The HDF observations define the time axis, even for a sparse, multi-date CSV.
 * Only fall back to the table when there are no timestamped observations. */
export function makeTimeline(files: FileTimeInfo[], rows: ParamSeriesRow[]) {
  const origin = originMillis(files.find(f => f.time)?.time ?? rows[0]?.Time)
  const items = files.flatMap(({ name, time, params }) =>
    time ? [{ name, time, params, t: relativeMillis(time, origin) }] : [],
  ).sort((a, b) => a.t - b.t)
  const times = items.length ? items.map(item => item.t)
    : rows.map(row => relativeMillis(row.Time, origin)).sort((a, b) => a - b)
  const start = times[0] ?? 0
  const end = times.at(-1) ?? start
  let minSpan = (end - start) / 2
  for (let i = 1; i < times.length; i++) {
    const step = times[i] - times[i - 1]
    if (step > 0) minSpan = Math.min(minSpan, 4 * step)
  }
  return { origin, items, start, end, minSpan }
}

export type Timeline = ReturnType<typeof makeTimeline>

export function timeWindow(axis: Timeline, start: number, span: number): TimeRange {
  const width = Math.max(axis.minSpan, span)
  if (width >= axis.end - axis.start) return { start: axis.start, end: axis.end }
  if (start <= axis.start) return { start: axis.start, end: axis.start + width }
  if (start + width >= axis.end) return { start: axis.end - width, end: axis.end }
  return { start, end: start + width }
}

export function inRange(t: number, view: TimeRange) {
  return t >= view.start && t <= view.end
}

export function position(t: number, { start, end }: TimeRange) {
  return start === end ? 0.5 : (t - start) / (end - start)
}
