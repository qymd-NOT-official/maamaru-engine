import { afterEach, expect, it, vi } from 'vitest'
import { groupScripts, serverFeatures } from './serverFeatures'
import { dailySettingsSource } from './components/dailySettingsSource'
import { chartTicks, percent, tickText } from './components/timelineChart'

afterEach(() => vi.unstubAllGlobals())

it('两服共用任务分类，未知玩法仍可用，流程编辑器不混入单项玩法', () => {
  for (const prefix of ['', 'jp-']) {
    const keys = ['daily', 'sortie', 'forge', 'workflow', 'unknown']
    const info = { label: '测试', desc: '', params: [] }
    const groups = groupScripts(Object.fromEntries(keys.map(k => [prefix + k, info])))
    expect(groups.map(g => g.label)).toEqual(['日常配置', '出阵配置', '后勤配置', '其他配置'])
    expect(groups.flatMap(g => g.entries.map(([k]) => k))).toEqual(keys.filter(k => k !== 'workflow').map(k => prefix + k))
  }
  expect(serverFeatures('jp').lists.map(item => item.field)).toEqual(['repair_blacklist'])
  expect(serverFeatures('cn').lists).toHaveLength(3)
})

it('时间轴按各服时间范围定位，同一时刻保留自然日和跨日的不同含义', () => {
  expect(chartTicks(1440, true)).toEqual([0, 360, 720, 1080, 1440])
  expect(chartTicks(1680)).toEqual([0, 240, 480, 720, 960, 1200, 1440, 1680])
  expect(tickText(1440, 1440)).toBe('24:00')
  expect(tickText(1440, 1680)).toBe('次日 0:00')
  expect(percent(720, 1440)).toBe(50)
  expect(percent(840, 1680)).toBe(50)
})

it('日服日课的读写、开工、停止都走日服，不触发国服工作流', async () => {
  const paths: string[] = []
  const params = { steps: ['内番'], duty_restart: false }
  const scripts = { 'jp-daily': { params: [
    { key: 'steps', options: ['内番'], default: [] }, { key: 'duty_restart', default: true },
  ] } }
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    paths.push(url)
    if (url.includes('scripts/run')) expect(JSON.parse(String(init?.body))).toEqual({ script: 'jp-daily', params })
    const data = url.includes('saved-settings') ? { params: { 'jp-daily': params } } : { scripts, params, ok: true }
    return { ok: true, json: async () => data }
  })
  const source = dailySettingsSource('jp')
  const daily = await source.load([])
  expect(daily.rows[0].enabled).toBe(true)
  const saved = await source.save(daily.rows, daily.preset)
  await source.start(saved.params)
  await source.stop()
  expect(paths).toEqual(['/api/scripts?server=jp', '/api/saved-settings?server=jp',
    '/api/gameplay-settings/jp-daily?server=jp', '/api/scripts/run?server=jp', '/api/scripts/stop?server=jp'])
})
