import type { ChannelMeta, MultiChannelData, Params } from './types'

export type HeaderParams = { [K in keyof Params]: number | null }
export type FileTimeInfo = { name: string; time: string | null; params: HeaderParams }
export type ParamSeriesRow = Params & { Time: string }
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
  async function request<T>(route: string, body?: object, signal?: AbortSignal): Promise<T> {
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
    return response.json()
  }

  return {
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
