import type { ChannelMeta, MultiChannelData, Params } from './types'

export type HeaderParams = { [K in keyof Params]: number | null }
export type FileTimeInfo = { name: string; time: string | null; params: HeaderParams; smartProduct?: 'mfs' | 'fch' | null }
export type ParamSeriesRow = Params & { Time: string }
export type SmartOptions = { files: string[]; mode: 'csv' | 'disk'; maxSpan: number; maxGap: number | null }
export type SmartRow = {
  time: string
  filename: string
  params: ParamSeriesRow | null
  status: 'manual' | 'disk' | 'tracked' | 'linear_disagreement' | 'linear_support' | 'linear_grid' | 'gap' | 'unbracketed'
  channels: number
  weight: number
  departure: number | null
  scatter: number | null
  closure: number | null
  split: number | null
}
export type ContextSource = 'aia304' | 'lasco-c2'
export type ContextImage = {
  time: string
  image: string
  /** North-up image edges and dimensions in helioprojective arcseconds. */
  left: number
  top: number
  width: number
  height: number
}
export type Paths = { dataRoot: string; outputFile: string }
export type Workspace = Paths & { files: FileTimeInfo[]; rows: ParamSeriesRow[] }
export type BrowseResult = {
  cwd: string
  parent: string | null
  dirs: string[]
  csvs: string[]
}

export function storedPaths(): Paths {
  return {
    dataRoot: sessionStorage.getItem('dataRoot') ?? '',
    outputFile: sessionStorage.getItem('outputFile') ?? '',
  }
}

export function rememberPaths(paths: Paths) {
  sessionStorage.setItem('dataRoot', paths.dataRoot)
  sessionStorage.setItem('outputFile', paths.outputFile)
}

// A request keeps the selection it was created with, even during navigation.
// Empty headers explicitly select the server defaults on the first visit.
export function createApi({ dataRoot, outputFile }: Paths) {
  async function fetchApi(route: string, body?: object, signal?: AbortSignal) {
    const response = await fetch('/api/' + route, {
      method: body ? 'POST' : 'GET',
      headers: {
        'X-Data-Root': encodeURIComponent(dataRoot),
        'X-Output-File': encodeURIComponent(outputFile),
        ...(body && { 'Content-Type': 'application/json' }),
      },
      body: body && JSON.stringify(body),
      signal,
      cache: 'no-store',
    })
    if (!response.ok) {
      const error = await response.json().catch(() => null)
      throw new Error(error?.detail ?? `Request failed (${response.status} ${response.statusText})`)
    }
    return response
  }

  async function request<T>(route: string, body?: object, signal?: AbortSignal): Promise<T> {
    return (await fetchApi(route, body, signal)).json()
  }

  async function smartRefra(options: SmartOptions, signal: AbortSignal, progress: (done: number, total: number) => void) {
    const response = await fetchApi('smart-refra', options, signal)
    if (!response.body) throw new Error('No response from tracker.')
    const stream = response.body.pipeThrough(new TextDecoderStream()).getReader()
    const rows: SmartRow[] = []
    let pending = ''
    while (true) {
      const { value, done } = await stream.read()
      if (done) break
      const lines = (pending + value).split('\n')
      pending = lines.pop() ?? ''
      for (const line of lines) {
        const event = JSON.parse(line)
        if (event.error !== undefined) throw new Error(event.error || 'Tracking failed.')
        if (event.row) rows.push(event.row)
        progress(event.done, event.total)
      }
    }
    if (pending || rows.length !== options.files.length) throw new Error('Incomplete series. Run again.')
    return rows
  }

  return {
    smartRefra,
    commitSmart: (rows: SmartRow[], anchors: SmartRow[]) => {
      const values = ({ filename, time, params }: SmartRow) => ({ filename, time, ...params })
      return request<{ added: number }>('smart-refra/commit', {
        rows: rows.map(values), anchors: anchors.map(values),
      })
    },
    workspace: (signal?: AbortSignal) => request<Workspace>('workspace', undefined, signal),
    browse: (path: string, signal: AbortSignal) =>
      request<BrowseResult>('browse?' + new URLSearchParams({ path }), undefined, signal),
    channels: (filename: string, signal: AbortSignal) =>
      request<{ channels: ChannelMeta[] }>('channel-list?' + new URLSearchParams({ filename }), undefined, signal),
    context: (filename: string, source: ContextSource, signal: AbortSignal) =>
      request<ContextImage>('context?' + new URLSearchParams({ filename, source }), undefined, signal),
    contours: (filename: string, contour: number, power: number, indices: number[], signal: AbortSignal) => {
      const params = new URLSearchParams({
        filename,
        contour_value: String(contour),
        value_power_index: String(power),
        channels: indices.join(','),
      })
      return request<MultiChannelData>('contours?' + params, undefined, signal)
    },
    autoFit: (filename: string, signal: AbortSignal) =>
      request<HeaderParams & { nUsed: number; nRequired: number }>('auto-fit', { filename }, signal),
    commit: (filename: string, params: Params) =>
      request('commit-params', { filename, ...params }),
    uncommit: (filename: string) => request('uncommit', { filename }),
    updateHeader: (filename: string) => request<{ time: string }>('update-header', { filename }),
    updateAllHeaders: () => request<{ updated: string[]; skipped: string[] }>('update-all-headers', {}),
  }
}

export type Api = ReturnType<typeof createApi>
