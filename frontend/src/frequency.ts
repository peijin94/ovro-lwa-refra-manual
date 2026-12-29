import { interpolateRgb, piecewise, scaleSequential } from 'd3'
import palette from '../../frequency-colors.json'

// Keep each frequency the same color across frames, plots and selections.
export const frequencyColor = scaleSequential(piecewise(interpolateRgb, palette.colors))
  .domain([palette.minMHz, palette.maxMHz])
  .clamp(true)
