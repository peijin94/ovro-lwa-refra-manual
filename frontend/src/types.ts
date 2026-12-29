export type ChannelMeta = {
  id: string
  index: number
  /** Channel center frequency in Hz */
  freqHz: number
  /** Peak finite pixel in the decoded image (K), or null if none is finite. */
  peakTbK: number | null
  /** max(image) / RMS of the upper-right 10% corner, or null if undefined */
  snr?: number | null
}

export type ChannelContourPoint = {
  x: number
  y: number
}

export type ChannelContour = {
  channelId: string
  /** Contour level in whatever units the backend uses (e.g. Jy/beam) */
  level: number
  points: ChannelContourPoint[]
}

export type SpatialExtent = {
  xMin: number
  xMax: number
  yMin: number
  yMax: number
}

export type MultiChannelData = {
  solarRadiusArcsec?: number | null
  channels: ChannelMeta[]
  contours: ChannelContour[]
  spatialExtent: SpatialExtent
}

export type Params = {
  px0: number
  py0: number
  px1: number
  py1: number
}

export type ChannelRange = {
  start: number
  end: number
}
