import { useEffect, useState } from 'react'
import type { Api, BrowseResult } from '../api'

type CsvBrowserProps = {
  api: Api
  onClose: () => void
  onSelect: (path: string) => void
}

export function CsvBrowser({ api, onClose, onSelect }: CsvBrowserProps) {
  const [path, setPath] = useState('')
  const [listing, setListing] = useState<BrowseResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const { cwd = '', parent, dirs = [], csvs = [] } = listing ?? {}

  useEffect(() => {
    const controller = new AbortController()
    api.browse(path, controller.signal).then((result) => {
      if (!controller.signal.aborted) {
        setListing(result)
        setError(null)
      }
    }).catch((err) => {
      if (!controller.signal.aborted) setError(err.message)
    })
    return () => controller.abort()
  }, [api, path])

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [onClose])

  const join = (name: string) => (cwd.endsWith('/') ? `${cwd}${name}` : `${cwd}/${name}`)

  return (
    <div className="browser-overlay" onClick={onClose}>
      <div className="browser-dialog panel" onClick={(e) => e.stopPropagation()}>
        <div className="panel-title">Select CSV file</div>
        <div className="browser-path">{cwd}</div>
        {error && <div className="browser-error">{error}</div>}
        <div className="browser-list">
          {parent && (
            <button type="button" className="browser-row" onClick={() => setPath(parent)}>
              .. (up)
            </button>
          )}
          {dirs.map((d) => (
            <button key={d} type="button" className="browser-row dir" onClick={() => setPath(join(d))}>
              {d}/
            </button>
          ))}
          {csvs.map((f) => (
            <button
              key={f}
              type="button"
              className="browser-row csv"
              onClick={() => onSelect(join(f))}
            >
              {f}
            </button>
          ))}
          {dirs.length === 0 && csvs.length === 0 && (
            <div className="browser-empty">Empty folder</div>
          )}
        </div>
        <div className="browser-actions">
          <button type="button" className="load-data-button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </div>
    </div>
  )
}
