import { api } from '../api'
import { serverFeatures } from '../serverFeatures'
import type { ScriptParams, WorkflowPreset } from '../types'
import { dailyRows, jpDailyParams, jpDailyRows, listJumpDraft, type DailyRow } from './dailySettingsModel'

export function dailySettingsSource(server = '') {
  const { daily, dailySource } = serverFeatures(server)
  const scripted = dailySource === 'script'
  const status = () => api.scripts(server)

  async function load(activities: string[]) {
    if (scripted) {
      const [state, saved] = await Promise.all([status(), api.settings(server)])
      const settings = jpDailyRows(state.scripts[daily], saved.params?.[daily])
      return { ...settings, running: state.running, preset: null }
    }
    const [library, catalog, state] = await Promise.all([api.workflows(server), api.workflowNodes(server), status()])
    const preset = listJumpDraft.value || library.presets.find(p => p.id === 'builtin-daily')
    listJumpDraft.value = null
    if (!preset) throw new Error('默认日课没有加载出来，请重试')
    const rows = dailyRows(preset, catalog.nodes, activities)
    return { defs: catalog.nodes, rows, defaults: rows.filter(r => r.id !== 'sugar').map(r => r.label), running: state.running, preset }
  }

  async function save(rows: DailyRow[], preset: WorkflowPreset | null) {
    if (scripted) {
      const { params } = await api.saveGameplaySettings(daily, jpDailyParams(rows), server)
      return { params, preset: null }
    }
    if (!preset) throw new Error('默认日课没有加载出来，请重试')
    const result = await api.updateWorkflow(preset, server)
    if (!result.ok) throw new Error('日课没有保存成功')
    if (!result.preset?.daily_ui) throw new Error('日课设置未完整保存，请重试')
    return { preset: result.preset, params: null }
  }

  async function start(params: ScriptParams | null) {
    if (!scripted) return (await api.executeToday()).message
    if (!params) throw new Error('日课设置未加载')
    await api.run(daily, params, server)
    return '日课已开始'
  }

  async function stop() {
    if (!scripted) return (await api.stopToday()).message
    await api.stop(server)
    return '正在停止本次日课，定时安排不变'
  }
  return { daily, scripted, status, load, save, start, stop }
}
