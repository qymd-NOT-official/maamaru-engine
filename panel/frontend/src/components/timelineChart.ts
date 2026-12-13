import type { DayTimelineMarker } from '../types'

export interface ChartBlock {
  key: string
  left: number
  width?: number
  cls?: string
  title: string
  lane: 'expedition' | 'task' | 'suggest'
}

export interface TimelineChartData {
  minutes: number
  now: number
  markers: DayTimelineMarker[]
  blocks: ChartBlock[]
  labels: [string, string]
  note: string
  heading: string
  rows: { key: string; time: string; title: string; detail: string; tone: string; current: boolean }[]
}

export function percent(minute: number, minutes: number) {
  return Math.min(100, Math.max(0, minute / minutes * 100))
}

export function chartTicks(minutes: number, compact = false) {
  const ticks = []
  for (let minute = 0; minute < minutes; minute += compact ? (minutes === 1440 ? 360 : 480) : 240) ticks.push(minute)
  return [...ticks, minutes]
}

export function tickText(minute: number, minutes: number, compact = false) {
  const tomorrow = minutes > 1440 && minute >= 1440
  const prefix = tomorrow && (!compact || minute === 1440) ? '次日 ' : ''
  return prefix + (minute / 60 - (tomorrow ? 24 : 0)) + (compact ? '时' : ':00')
}
