import type { ParamField, WorkflowNode, WorkflowNodeDef, WorkflowPreset } from './types'

// Offline fixtures for a deliberately small subset of the JP task cards.
const outcome: ParamField = {
  key: 'outcome', type: 'select', label: '模拟结果', default: 'unknown',
  options: [['ok', '成功'], ['fail', '失败'], ['unknown', '未知']],
}
export const jpNodes: WorkflowNodeDef[] = [
  { type: 'jp-duty', label: '日服内番', category: 'chore', desc: '模拟收取内番结果。',
    params: [{ key: 'restart', type: 'toggle', label: '模拟续派', default: false }, outcome] },
  { type: 'jp-expedition-collect', label: '日服收远征', category: 'chore', desc: '模拟收取归来部队的结算。',
    params: [{ key: 'redispatch', type: 'toggle', label: '模拟原队再派', default: false }, outcome] },
  { type: 'jp-inbox-scan', label: '日服收件箱体检', category: 'chore', desc: '模拟检查待领物品。',
    params: [outcome] },
]

export function simulateStep(node: WorkflowNode) {
  const def = jpNodes.find(item => item.type === node.type)
  if (!def) return { ok: false, message: '未接入的积木，已停止' }
  if (Object.keys(node.params).some(key => !def.params.some(field => field.key === key)) ||
      def.params.some(field => field.type === 'toggle' && typeof node.params[field.key] !== 'boolean')) {
    return { ok: false, message: '参数无法确认，已停止' }
  }
  switch (node.params.outcome) {
    case 'ok': {
      const detail = node.type === 'jp-duty' ? (node.params.restart ? '收取并续派内番' : '只收取内番')
        : node.type === 'jp-expedition-collect' ? (node.params.redispatch ? '收取并按原队再派' : '只收取远征')
        : '检查待领物品'
      return { ok: true, message: '模拟成功 · ' + detail }
    }
    case 'fail': return { ok: false, message: '模拟失败，已停止' }
    default: return { ok: false, message: '模拟结果未知，已停止' }
  }
}

// One entry per preset keeps unrelated changes in other tabs independent.
const prefix = 'maamaru:jp:offline-workflow:v1:'
function readPreset(id: string): WorkflowPreset | null {
  const raw = localStorage.getItem(prefix + id)
  if (raw === null) return null
  const p = JSON.parse(raw)
  if (!p || p.id !== id || typeof p.name !== 'string' || !Array.isArray(p.nodes) ||
      p.nodes.length > 30 || p.nodes.some((n: WorkflowNode) => !n || typeof n.type !== 'string' ||
        !n.params || typeof n.params !== 'object' || Array.isArray(n.params)) ||
      p.daily_mode || (p.after && p.after !== 'none')) throw new Error('本地流程格式无法识别，请检查保存的数据')
  return p
}
export function jpPresets(): WorkflowPreset[] {
  return Object.keys(localStorage).filter(key => key.startsWith(prefix))
    .map(key => readPreset(key.slice(prefix.length))).filter((p): p is WorkflowPreset => p !== null)
}
function checkVersion(id: string, expected?: WorkflowPreset) {
  if (JSON.stringify(readPreset(id)) !== JSON.stringify(expected ?? null)) {
    throw new Error('这份流程已在其他页面变更，请重新载入后核对')
  }
}
export function saveJpPreset(preset: WorkflowPreset, expected?: WorkflowPreset) {
  const id = preset.id || crypto.getRandomValues(new Uint32Array(4)).join('-')
  checkVersion(id, expected)
  localStorage.setItem(prefix + id, JSON.stringify({ ...preset, id }))
  return id
}
export function deleteJpPreset(preset: WorkflowPreset) {
  checkVersion(preset.id, preset)
  localStorage.removeItem(prefix + preset.id)
}
