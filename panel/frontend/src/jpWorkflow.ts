import type { ScriptInfo, ScriptParams } from './types'

export interface JpStep {
  script: string
  params: ScriptParams
}

type Catalog = Record<string, ScriptInfo>

export function canAddStep(script: string, scripts: Catalog) {
  return script.startsWith('jp-') && script !== 'jp-daily' && script !== 'jp-workflow'
    && Object.hasOwn(scripts, script)
}

export function newStep(script: string, scripts: Catalog): JpStep {
  if (!canAddStep(script, scripts)) throw new Error('这个任务不能加入日服流程')
  const params: ScriptParams = {}
  for (const field of scripts[script].params) {
    if (field.type === 'note') continue
    const value = field.default ?? ''
    params[field.key] = Array.isArray(value) ? [...value] : value
  }
  if (script === 'jp-pumpkin') params.max_skips = 0
  return { script, params }
}

// 保留不可用步骤的位置，方便玩家删除，不能静默跳过后继续执行。
export function workflowSteps(nodes: unknown): JpStep[] {
  if (!Array.isArray(nodes)) return []
  return nodes.map(node => node && typeof node.script === 'string' && node.params
    && typeof node.params === 'object' && !Array.isArray(node.params)
    ? node : { script: '', params: {} })
}

export function stepProblem(step: JpStep, scripts: Catalog): string {
  if (!canAddStep(step.script, scripts)) return '任务不可用，请移除此步骤'
  if (step.script === 'jp-formation-preset') {
    const options = scripts[step.script].params.find(field => field.key === 'preset_id')?.options
    if (!step.params.preset_id || !options?.some(option => Array.isArray(option) && option[0] === step.params.preset_id))
      return '请选择有效的部队预设'
  }
  return ''
}
