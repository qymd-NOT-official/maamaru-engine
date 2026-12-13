import { afterEach, expect, it, vi } from 'vitest'
import { api } from './api'
import { serverFeatures } from './serverFeatures'

afterEach(() => vi.unstubAllGlobals())

it('keeps JP goals, candidates and preset writes on JP routes without execution', async () => {
  const fetcher = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }))
  vi.stubGlobal('fetch', fetcher)
  await api.planning('jp')
  await api.addPlanningGoal({ resource: '小判', target: 200000, goal_mode: 'amount_target' }, 'jp')
  await api.deletePlanningGoal(1, 'jp')
  await api.honmaruProfile('jp')
  await api.customFormations('jp')
  await api.saveCustomFormation({ name: '日服', target_team: 2, slots: {} }, undefined, 'jp')
  await api.saveCustomFormation({ name: '修改', target_team: 2, slots: {} }, 'f1', 'jp')
  await api.deleteCustomFormation('f1', 'jp')
  expect(fetcher.mock.calls.map(call => String((call as unknown[])[0]))).toEqual([
    '/api/planning?server=jp', '/api/planning/goals?server=jp', '/api/planning/goals/1?server=jp',
    '/api/data/honmaru-profile?server=jp', '/api/custom-formations?server=jp',
    '/api/custom-formations?server=jp', '/api/custom-formations/f1?server=jp', '/api/custom-formations/f1?server=jp',
  ])
})

it('keeps JP appearance requests separate from CN settings', async () => {
  const fetcher = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }))
  vi.stubGlobal('fetch', fetcher)
  await api.settings('jp')
  await api.saveBackdrop('#aabbcc', 'jp')
  await api.saveScenery('winter', 'jp')
  await api.saveCompanion('hasebe', 'jp')
  await api.saveTheme('pixel', 'jp')
  await api.settings()
  expect(fetcher.mock.calls.map(call => String((call as unknown[])[0]))).toEqual([
    ...Array(5).fill('/api/saved-settings?server=jp'), '/api/saved-settings',
  ])
})

it('keeps JP sortie params on the JP settings file', async () => {
  const fetcher = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }))
  vi.stubGlobal('fetch', fetcher)
  await api.saveSettings({ 'jp-sortie': { team_no: '2', rounds: 3 } }, 'jp')
  await api.saveSettings({ daily: { sortie_mode: 'raid' } })
  expect(fetcher.mock.calls.map(call => String((call as unknown[])[0]))).toEqual([
    '/api/saved-settings?server=jp', '/api/saved-settings',
  ])
})

it('keeps JP expedition params on the JP settings file', async () => {
  const fetcher = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }))
  vi.stubGlobal('fetch', fetcher)
  await api.saveSettings({ 'jp-expedition': { team_no: '1', era: '1', map_slot: '1', map_name: '鳥羽・伏見' } }, 'jp')
  await api.saveSettings({ 'jp-sortie': { team_no: '2', rounds: 1 } }, 'jp')
  expect(fetcher.mock.calls.map(call => String((call as unknown[])[0]))).toEqual([
    '/api/saved-settings?server=jp', '/api/saved-settings?server=jp',
  ])
})

it('routes JP script list to the JP filter', async () => {
  const fetcher = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }))
  vi.stubGlobal('fetch', fetcher)
  await api.scripts('jp')
  await api.scripts()
  expect(fetcher.mock.calls.map(call => String((call as unknown[])[0]))).toEqual([
    '/api/scripts?server=jp', '/api/scripts',
  ])
})

it('routes JP homepage reads and editable profile/notes to JP only', async () => {
  const fetcher = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }))
  vi.stubGlobal('fetch', fetcher)
  await api.honmaruHome('jp')
  await api.honmaruSituation('jp')
  await api.refreshHonmaruSituation('jp')
  await api.saveHonmaruProfile({ honmaru_name: '日服', saniwa_name: '', province: '', attendant: '', motto: '', joined_on: '', avatar: '' }, 'jp')
  await api.saveHonmaruNote('日服小记', undefined, 'jp')
  await api.saveHonmaruNote('修改小记', 'note-id', 'jp')
  expect(fetcher.mock.calls.map(call => String((call as unknown[])[0]))).toEqual([
    '/api/honmaru-home?server=jp', '/api/honmaru-home/situation?server=jp',
    '/api/honmaru-home/situation/refresh?server=jp', '/api/honmaru-home/profile?server=jp',
    '/api/honmaru-home/notes?server=jp', '/api/honmaru-home/notes/note-id?server=jp',
  ])
})


it('keeps office layout, workflow editing and launch on the selected server', async () => {
  const fetcher = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }))
  vi.stubGlobal('fetch', fetcher)
  const preset = { id: 'abc', name: '内番', nodes: [{ type: 'jp-duty', params: {} }] }
  await api.homeLayout('jp')
  await api.saveHomeLayout(['wf:abc'], [], 'jp')
  await api.workflows('jp')
  await api.workflowNodes('jp')
  await api.createWorkflow(preset, 'jp')
  await api.updateWorkflow(preset, 'jp')
  await api.run(serverFeatures('jp').workflow, { workflow_id: preset.id }, 'jp')
  await api.deleteWorkflow(preset.id, 'jp')
  await api.workflows('cn')
  const calls = fetcher.mock.calls as unknown as [string, RequestInit][]
  expect(calls.map(([url]) => url)).toEqual([
    '/api/home-layout?server=jp', '/api/home-layout?server=jp', '/api/workflows?server=jp',
    '/api/workflows/nodes?server=jp', '/api/workflows?server=jp', '/api/workflows/abc?server=jp',
    '/api/scripts/run?server=jp', '/api/workflows/abc?server=jp', '/api/workflows',
  ])
  expect(JSON.parse(String(calls[6][1].body))).toEqual({ script: 'jp-workflow', params: { workflow_id: 'abc' } })
  expect(serverFeatures('cn').workflow).toBe('workflow')
})
