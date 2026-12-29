import { useEffect, useMemo, useRef, useState } from 'react'
import * as d3 from 'd3'
import palette from '../../../frequency-colors.json'
import type { Api, ContextImage, ContextSource } from '../api'
import type { MultiChannelData, Params } from '../types'

type ContourPanelProps = {
  api: Api
  selectedFile: string | null
  data: MultiChannelData
  params: Params
  drawSun: boolean
}

type ContextRequest = { api: Api; file: string }
type Layer = { request: ContextRequest; image?: ContextImage; error?: string }

function useLayer(request: ContextRequest | null, source: ContextSource) {
  const [layer, setLayer] = useState<Layer | null>(null)
  useEffect(() => {
    if (!request) return
    const controller = new AbortController()
    const { signal } = controller
    request.api.context(request.file, source, signal).then(image => {
      if (!signal.aborted) setLayer({ request, image })
    }).catch(error => {
      if (!signal.aborted) setLayer({ request, error: String(error) })
    })
    return () => controller.abort()
  }, [request, source])
  // Never paint the previous frame while the next lookup is in flight.
  return layer?.request === request ? layer : null
}

function LayerStatus({ name, layer }: { name: string; layer: Layer | null }) {
  return (
    <span title={layer?.error}>
      {name} · {layer?.image ? layer.image.time.replace('T', ' ') + ' UTC'
        : layer?.error ? 'Unavailable' : 'Loading…'}
    </span>
  )
}

const skyLimit = 6000 // arcsec on either side of the solar center at 1×
const minZoom = 0.5
const maxZoom = 16
const skyBounds = `${-skyLimit} ${-skyLimit} ${2 * skyLimit} ${2 * skyLimit}`
const contourLine = d3.line<{ x: number; y: number }>()
  .x(p => p.x)
  .y(p => -p.y)
  .curve(d3.curveCatmullRom.alpha(0.5))

// Keep each physical frequency the same color across frames and channel selections.
const frequencyColor = d3.scaleSequential(d3.piecewise(d3.interpolateRgb, palette.colors))
  .domain([palette.minMHz, palette.maxMHz])
  .clamp(true)

export function ContourPanel({
  api,
  selectedFile,
  data,
  params,
  drawSun,
}: ContourPanelProps) {
  const viewport = useRef<SVGSVGElement | null>(null)
  const [view, setView] = useState(d3.zoomIdentity)
  const zoom = useMemo(() => {
    const edge = skyLimit / minZoom
    return d3.zoom<SVGSVGElement, unknown>()
      .extent([[-skyLimit, -skyLimit], [skyLimit, skyLimit]])
      .translateExtent([[-edge, -edge], [edge, edge]])
      .scaleExtent([minZoom, maxZoom])
      .on('zoom', (event: d3.D3ZoomEvent<SVGSVGElement, unknown>) => setView(event.transform))
  }, [])

  useEffect(() => {
    if (!viewport.current) return
    const plot = d3.select(viewport.current).call(zoom)
    return () => { plot.on('.zoom', null) }
  }, [zoom])

  function changeZoom(factor: number) {
    if (!viewport.current) return
    const plot = d3.select(viewport.current)
    if (factor === 1) plot.call(zoom.transform, d3.zoomIdentity)
    else plot.call(zoom.scaleBy, factor)
  }

  const [loadContext, setLoadContext] = useState(false)
  const request = useMemo(() => loadContext && selectedFile ? { api, file: selectedFile } : null,
    [api, selectedFile, loadContext])
  const aia = useLayer(request, 'aia304')
  const c2 = useLayer(request, 'lasco-c2')

  const selectedContours = useMemo(() => {
    const { px0, py0, px1, py1 } = params

    const byChannel = d3.group(data.contours, contour => contour.channelId)
    const channels = data.channels.filter(ch => byChannel.has(ch.id)).sort((a, b) => a.index - b.index)
    return channels.flatMap(ch => {
      const color = frequencyColor(ch.freqHz / 1e6)
      const invF2 = 1 / (ch.freqHz * ch.freqHz)
      // px0/py0 are the fitted apparent-Sun offsets, same convention as
      // lwasolarutl.refraction_corr. Subtract them so the contours move
      // back onto the solar center.
      const xOffset = px0 * invF2 + px1
      const yOffset = py0 * invF2 + py1

      return byChannel.get(ch.id)!.map((contour, j) => {
        const points = contour.points.map(p => ({ x: p.x - xOffset, y: p.y - yOffset }))
        return <path key={`${ch.id}-${j}`} data-channel={ch.index}
          d={contourLine(points) ?? ''} stroke={color} />
      })
    })
  }, [data, params])

  return (
    <div className="panel">
      <div className="controls-header contour-heading">
        <div className="panel-title">Contour</div>
        <label className="context-toggle" title="Fetch nearest AIA 304 Å and LASCO C2 images from Helioviewer">
          <input type="checkbox" className="control-checkbox" checked={loadContext}
            onChange={event => setLoadContext(event.target.checked)} />
          Load context
        </label>
        <div className="zoom-controls" role="group" aria-label="Contour zoom">
          <button type="button" aria-label="Zoom out contour" title="Zoom out"
            disabled={view.k <= minZoom} onClick={() => changeZoom(0.5)}>−</button>
          <span>{Number(view.k.toFixed(2))}×</span>
          <button type="button" aria-label="Zoom in contour" title="Zoom in"
            disabled={view.k >= maxZoom} onClick={() => changeZoom(2)}>+</button>
          <button type="button" aria-label="Reset contour view" title="Return to 1× and center the Sun"
            disabled={view.k === 1 && view.x === 0 && view.y === 0}
            onClick={() => changeZoom(1)}>Reset</button>
        </div>
      </div>
      <div className="contour-svg-wrapper">
        <div className="contour-svg-inner">
          {/* All layers use one helioprojective coordinate system, with solar north up. */}
          <svg ref={viewport} className="contour-svg" viewBox={skyBounds} overflow="hidden">
            <title>Scroll to zoom at the pointer · Drag to pan</title>
            <g transform={view.toString()}>
              {request && (
                <g className="solar-context">
                  {[c2?.image, aia?.image].map((image, i) => image && (
                    <image key={i} href={image.image} x={image.left} y={-image.top}
                      width={image.width} height={image.height} preserveAspectRatio="none"
                      opacity={i === 0 ? 0.65 : 1} />
                  ))}
                </g>
              )}
              <g fill="none" strokeWidth={1.2} strokeOpacity={0.9}>
                {selectedContours}
              </g>
              {drawSun && (
                <g className="solar-guides" pointerEvents="none" stroke="#e2e8f0">
                  <line x1={0} x2={0} y1={view.invertY(-skyLimit)} y2={view.invertY(skyLimit)} strokeOpacity={0.65} />
                  <line y1={0} y2={0} x1={view.invertX(-skyLimit)} x2={view.invertX(skyLimit)} strokeOpacity={0.65} />
                  <circle cx={0} cy={0} r={data.solarRadiusArcsec ?? 960} stroke="#fff"
                    fill="none" strokeWidth={1.6} strokeLinecap="round" strokeDasharray="0.1,4" />
                </g>
              )}
            </g>
          </svg>
          {!selectedContours.length && <div className="contour-empty">No contours at this range</div>}
        </div>
      </div>
      <div className="frequency-legend" title="Red indicates longer wavelengths, blue indicates shorter wavelengths">
        {palette.minMHz} MHz
        <span style={{ background: `linear-gradient(to right, ${palette.colors.join(',')})` }} />
        {palette.maxMHz} MHz
      </div>
      {request && (
        <div className="context-status" role="status">
          <LayerStatus name="AIA 304 Å" layer={aia} />
          <LayerStatus name="LASCO C2" layer={c2} />
        </div>
      )}
    </div>
  )
}

