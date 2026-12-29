import { useEffect, useMemo, useRef, useState } from 'react'
import * as d3 from 'd3'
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

const size = 700
const skyLimit = 6000

function jetColor(t: number): string {
  // Clamp t to [0, 1]
  const tt = Math.max(0, Math.min(1, t))
  // Simple jet-like approximation
  const r = Math.max(0, Math.min(1, 1.5 - Math.abs(4 * tt - 3)))
  const g = Math.max(0, Math.min(1, 1.5 - Math.abs(4 * tt - 2)))
  const b = Math.max(0, Math.min(1, 1.5 - Math.abs(4 * tt - 1)))
  return d3.rgb(r * 255, g * 255, b * 255).formatHex()
}

export function ContourPanel({
  api,
  selectedFile,
  data,
  params,
  drawSun,
}: ContourPanelProps) {
  const overlay = useRef<SVGGElement | null>(null)
  const [loadContext, setLoadContext] = useState(false)
  const request = useMemo(() => loadContext && selectedFile ? { api, file: selectedFile } : null,
    [api, selectedFile, loadContext])
  const aia = useLayer(request, 'aia304')
  const c2 = useLayer(request, 'lasco-c2')

  const selectedContours = useMemo(() => {
    const { px0, py0, px1, py1 } = params

    const items: {
      channelIndex: number
      points: { x: number; y: number }[]
    }[] = []

    for (const ch of data.channels) {
      const contoursForChannel = data.contours.filter((c) => c.channelId === ch.id)

      const invF2 = 1 / (ch.freqHz * ch.freqHz)
      // px0/py0 are the fitted apparent-Sun offsets, same convention as
      // lwasolarutl.refraction_corr. Subtract them so the contours move
      // back onto the solar center.
      const xOffset = px0 * invF2 + px1
      const yOffset = py0 * invF2 + py1

      for (const contour of contoursForChannel) {
        const shiftedPoints = contour.points.map((p) => ({
          x: p.x - xOffset,
          y: p.y - yOffset,
        }))
        items.push({
          channelIndex: ch.index,
          points: shiftedPoints,
        })
      }
    }

    return items
  }, [data, params])

  useEffect(() => {
    const svgEl = overlay.current
    if (!svgEl) return

    const svg = d3.select(svgEl)
    svg.selectAll('*').remove()

    // Both axes use the same pixel span (size - 50) so the sky aspect ratio
    // is 1:1. Unequal spans stretch the image and turn circles (e.g. the
    // solar disk below) into ellipses.
    const xScale = d3
      .scaleLinear()
      .domain([-skyLimit, skyLimit])
      .range([40, size - 10])

    const yScale = d3
      .scaleLinear()
      .domain([-skyLimit, skyLimit])
      .range([size - 40, 10])

    // Build a jet-like colormap over channel indices.
    const uniqueChannels = Array.from(new Set(selectedContours.map((c) => c.channelIndex))).sort(
      (a, b) => a - b,
    )
    const nChan = uniqueChannels.length || 1
    const channelToColor = new Map<number, string>()
    uniqueChannels.forEach((chIdx, i) => {
      const t = nChan === 1 ? 0.5 : i / (nChan - 1)
      channelToColor.set(chIdx, jetColor(t))
    })

    const line = d3
      .line<{ x: number; y: number }>()
      .x((p) => xScale(p.x))
      .y((p) => yScale(p.y))
      .curve(d3.curveCatmullRom.alpha(0.5))

    svg
      .append('rect')
      .attr('x', 40)
      .attr('y', 10)
      .attr('width', size - 50)
      .attr('height', size - 50)
      .attr('fill', 'none')
      .attr('stroke', '#1f2937')
      .attr('stroke-width', 1)

    const g = svg.append('g')

    g.selectAll('path')
      .data(selectedContours)
      .enter()
      .append('path')
      .attr('data-channel', (d) => d.channelIndex)
      .attr('d', (d) => line(d.points) ?? '')
      .attr('fill', 'none')
      .attr('stroke', (d) => channelToColor.get(d.channelIndex) ?? '#22d3ee')
      .attr('stroke-width', 1.2)
      .attr('opacity', 0.9)

    // Solar references stay in sky coordinates as the contours move.
    if (drawSun) {
      const sunGroup = svg.append('g').attr('class', 'solar-guides').attr('pointer-events', 'none')
      const cx = xScale(0)
      const cy = yScale(0)
      const r = Math.abs(xScale(data.solarRadiusArcsec ?? 960) - cx)
      const [left, right] = xScale.range()
      const [bottom, top] = yScale.range()
      for (const [x1, y1, x2, y2] of [
        [cx, bottom, cx, top],
        [left, cy, right, cy],
      ]) {
        sunGroup.append('line')
          .attr('x1', x1).attr('y1', y1)
          .attr('x2', x2).attr('y2', y2)
          .attr('stroke', '#e2e8f0')
          .attr('stroke-opacity', 0.65)
          .attr('stroke-width', 1)
      }
      sunGroup
        .append('circle')
        .attr('cx', cx)
        .attr('cy', cy)
        .attr('r', r)
        .attr('fill', 'none')
        .attr('stroke', '#ffffff')
        .attr('stroke-width', 1.6)
        .attr('stroke-linecap', 'round')
        .attr('stroke-dasharray', '0.1,4')
    }
  }, [selectedContours, drawSun, data.solarRadiusArcsec])

  return (
    <div className="panel">
      <div className="controls-header">
        <div className="panel-title">Contour</div>
        <label className="context-toggle" title="Fetch nearest AIA 304 Å and LASCO C2 images from Helioviewer">
          <input type="checkbox" className="control-checkbox" checked={loadContext}
            onChange={event => setLoadContext(event.target.checked)} />
          Load context
        </label>
      </div>
      <div className="contour-svg-wrapper">
        <div className="contour-svg-inner">
          <svg viewBox={`0 0 ${size} ${size}`} className="contour-svg">
            {request && (
              <svg className="solar-context" x={40} y={10} width={size - 50} height={size - 50}
                viewBox={`${-skyLimit} ${-skyLimit} ${2 * skyLimit} ${2 * skyLimit}`} overflow="hidden">
                <rect x={-skyLimit} y={-skyLimit} width={2 * skyLimit} height={2 * skyLimit} fill="#030508" />
                {[c2?.image, aia?.image].map((image, i) => image && (
                  <image key={i} href={image.image} x={image.left} y={-image.top}
                    width={image.width} height={image.height} preserveAspectRatio="none"
                    opacity={i === 0 ? 0.65 : 1} />
                ))}
              </svg>
            )}
            <g ref={overlay} />
            {!selectedContours.length && (
              <text x={size / 2} y={request ? size - 15 : size / 2} textAnchor="middle"
                fill="#94a3b8" fontSize={14}>No contours at this range</text>
            )}
          </svg>
        </div>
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

