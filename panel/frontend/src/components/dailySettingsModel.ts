import type { ScriptInfo, ScriptParams, WorkflowNode, WorkflowNodeDef, WorkflowPreset } from '../types'
function clone<T>(value: T): T { return JSON.parse(JSON.stringify(value)) as T }
export type DailyRow = { id: string; label: string; enabled: boolean; nodes: WorkflowNode[] }
// 临时保留去名单页之前的日课草稿，返回规划时恢复，不写入用户配置。
export const listJumpDraft = { value: null as WorkflowPreset | null }
export const dailyGroups = [
  ['signin', '签到', 'signin', 'free_gift'],
  ['practice', '演练', 'practice'], ['naihanka', '内番', 'naihanka'],
  ['forge', '锻刀刀解', 'forge', 'dismantle'], ['synthesize', '合成', 'synthesize'], ['expedition', '指定远征', 'expedition'],
  ['yosari', '异去', 'yosari'], ['activity', '当期活动'],
  ['repair', '手入', 'daily_repair'], ['rewards', '任务奖励', 'task_rewards'], ['inbox', '领杂物箱', 'inbox_supplies'],
  ['scan', '收件箱体检', 'inbox_scan'],
  ['sugar', '炼糖', 'sugar'],
]
export function makeNode(type: string, defs: WorkflowNodeDef[]): WorkflowNode {
  const def = defs.find(d => d.type === type)
  return {type, params: Object.fromEntries((def?.params || []).filter(f => f.type !== 'note').map(f => [f.key, clone(f.default ?? '')]))}
}
export const autoActivityType = 'auto_activity'
export const activityTypes = [autoActivityType, 'raid', 'osaka', 'edocastle', 'hanafuda', 'pumpkin', 'kyouka', 'hyakki']
function currentActivity(rows: DailyRow[], defs: WorkflowNodeDef[], available: string[]): DailyRow[] {
  const row = rows.find(r => r.id === 'activity')
  if (row && row.nodes[0]?.type !== autoActivityType && available.length && !available.includes(row.nodes[0]?.type || '')) {
    const node = makeNode(available[0]!, defs)
    const team = row.nodes[0]?.params.team_no
    if (team != null && 'team_no' in node.params) node.params.team_no = team
    row.nodes = [node]
  }
  return rows
}
export function dailyRows(preset: WorkflowPreset, defs: WorkflowNodeDef[], activity: string | string[]): DailyRow[] {
  const available = typeof activity === 'string' ? (activity ? [activity] : []) : activity
  if (preset.daily_ui?.rows) {
    const saved = clone(preset.daily_ui.rows).filter(row => row.id !== 'boot').map(row => row.id === 'signin' ? {...row, label: '签到'} : row.id === 'expedition' ? {...row, label: '指定远征'} : row)
    if (!saved.some(row => row.id === 'synthesize')) {
      const old = saved.find(row => row.id === 'custom' && row.nodes.some(node => node.type === 'synthesize'))
      const nodes = old?.nodes.filter(node => node.type === 'synthesize') || [makeNode('synthesize', defs)]
      if (old) old.nodes = old.nodes.filter(node => node.type !== 'synthesize')
      saved.splice(saved.findIndex(row => row.id === 'forge') + 1, 0, {id: 'synthesize', label: '合成', enabled: old?.enabled || false, nodes})
    }
    return currentActivity(saved.filter(row => row.id !== 'custom' || row.nodes.length), defs, available)
  }
  const used = new Set<WorkflowNode>(preset.nodes.filter(n => ['boot_emulator', 'login'].includes(n.type)))
  const rows = dailyGroups.map(([id, label, ...types]) => {
    if (id === 'activity') types = activityTypes
    const found = preset.nodes.filter(n => types.includes(n.type))
    found.forEach(n => used.add(n))
    return {id: id!, label: label!, enabled: !!found.length || id === 'boot', nodes: id === 'activity' ? clone(found) : types.flatMap(t => { const matches = found.filter(n => n.type === t); return matches.length ? clone(matches) : [makeNode(t, defs)] })}
  })
  const oldSortie = preset.nodes.find(n => n.type === 'daily_sortie')
  if (oldSortie) {
    used.add(oldSortie)
    const mode = String(oldSortie.params.sortie_mode || 'none')
    const row = rows.find(r => r.id === (mode === 'yosari' ? 'yosari' : 'activity'))!
    if (mode !== 'none') {
      const node = makeNode(mode, defs)
      node.params = {...node.params, ...clone(oldSortie.params)}
      if (mode === 'yosari') Object.assign(node.params, {map_no: oldSortie.params.yosari_map_no ?? 1, loops: oldSortie.params.yosari_runs ?? 1, auto_refill: oldSortie.params.yosari_auto_refill ?? false})
      if (mode === 'kyouka') Object.assign(node.params, {difficulty: oldSortie.params.kyouka_difficulty ?? 3, runs: oldSortie.params.kyouka_runs ?? 1, auto_refill: oldSortie.params.kyouka_auto_refill ?? false, stop_on_fatigue: oldSortie.params.kyouka_stop_on_fatigue ?? true})
      if (mode === 'raid') Object.assign(node.params, {runs: oldSortie.params.raid_rounds ?? 3, auto_refill: true})
      if (mode === 'osaka') Object.assign(node.params, {floors: oldSortie.params.osaka_runs ?? 1, select_floor: oldSortie.params.osaka_select_floor ?? false, target_floor: oldSortie.params.osaka_target_floor ?? 81})
      if (mode === 'pumpkin') Object.assign(node.params, {difficulty: oldSortie.params.pumpkin_difficulty ?? 1, runs: oldSortie.params.pumpkin_runs ?? 4, watch: oldSortie.params.pumpkin_watch ?? ''})
      row.nodes = [node]; row.enabled = true
    }
  }
  const extras = preset.nodes.filter(n => !used.has(n) && !['snapshot', 'ledger_sync'].includes(n.type))
  if (extras.length) rows.push({id:'custom',label:'原有其他步骤',enabled:true,nodes:clone(extras)})
  return currentActivity(rows, defs, available)
}
export function compileDaily(rows: DailyRow[], tail: WorkflowNode[]): WorkflowNode[] {
  return clone([{type:'boot_emulator',params:{}}, {type:'login',params:{}}, ...rows.filter(r => r.enabled).flatMap(r => r.nodes), ...tail])
}

export function withRecommendedRuns(node: WorkflowNode, runs: number): WorkflowNode {
  if (node.type !== 'raid' || !Number.isInteger(runs) || runs < 1 || runs > 99) throw new Error('建议圈数暂不可用')
  return {...clone(node), params: {...clone(node.params), runs, auto_refill: true}}
}

// 定时开关组：旧配置缺键一律视为关（默认不自动动玩家的游戏）。
export function scheduleFlagsOf(daily_ui: WorkflowPreset['daily_ui']): { autoSchedule: boolean; autoExecutePlan: boolean } {
  return { autoSchedule: daily_ui?.autoSchedule === true, autoExecutePlan: daily_ui?.autoExecutePlan === true }
}


// 日服项目顺序来自执行器，参数仍按日服日课的扁平格式读写。
function jpStep(key: string) {
  if (key.startsWith('recipe_')) return '锻刀'
  if (key === 'sakura_before_dispatch') return '收远征'
  const groups: Record<string, string> = {
    forge: '锻刀', compose: '合成', sugar: '炼糖', dismantle: '刀解', duty: '内番',
    expedition: '收远征', practice: '演练', repair: '手入', sortie: '出阵',
  }
  return groups[key.split('_')[0]]
}

export function jpDailyRows(info: ScriptInfo, saved: ScriptParams = {}) {
  const steps = info.params.find(field => field.key === 'steps')
  const checked = saved.steps ?? steps?.default
  if (!steps?.options || !Array.isArray(checked)) throw new Error('日课项目读取失败')
  const defaults = Array.isArray(steps.default) ? steps.default : []
  const defs: WorkflowNodeDef[] = steps.options.map(option => {
    const label = Array.isArray(option) ? option[0] : String(option)
    return { type: 'jp-' + label, label, category: 'chore', desc: '',
      params: info.params.filter(field => jpStep(field.key) === label) }
  })
  const rows: DailyRow[] = defs.map(def => ({
    id: def.type, label: def.label, enabled: checked.includes(def.label),
    nodes: [{ type: def.type, params: Object.fromEntries(def.params.map(field =>
      [field.key, saved[field.key] ?? field.default])) }],
  }))
  return { defs, rows, defaults }
}

export function jpDailyParams(rows: DailyRow[]): ScriptParams {
  return { ...Object.assign({}, ...rows.map(row => row.nodes[0].params)),
    steps: rows.filter(row => row.enabled).map(row => row.label) }
}
