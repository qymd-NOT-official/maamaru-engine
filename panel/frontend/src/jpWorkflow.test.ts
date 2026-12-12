import { expect, test } from 'vitest'
import { canAddStep, newStep, stepProblem, workflowSteps } from './jpWorkflow'
import type { ScriptInfo } from './types'

const basic: ScriptInfo = { label: '任务', desc: '', params: [] }
const scripts: Record<string, ScriptInfo> = {
  'jp-sortie': { ...basic, params: [
    { key: 'auto_march', type: 'toggle', default: true },
    { key: 'rounds', type: 'number', default: 1 },
  ] },
  'jp-pumpkin': { ...basic, params: [{ key: 'max_skips', type: 'number', default: 4 }] },
  'jp-formation-preset': { ...basic, params: [
    { key: 'preset_id', type: 'select', default: '', options: [['pf1-hash', '测试']] },
  ] },
  'jp-daily': basic,
  'jp-workflow': basic,
  daily: basic,
}

test('日服流程只允许日服单项任务', () => {
  for (const key of ['jp-daily', 'jp-workflow', 'daily', 'jp-unknown']) {
    expect(canAddStep(key, scripts)).toBe(false)
    expect(() => newStep(key, scripts)).toThrow()
  }
})

test('相同任务互不影响，南瓜更新预算从零开始', () => {
  const step = newStep('jp-sortie', scripts)
  step.params.rounds = 55
  expect(newStep('jp-sortie', scripts).params).toEqual({ auto_march: true, rounds: 1 })
  expect(newStep('jp-pumpkin', scripts).params.max_skips).toBe(0)
  expect(scripts['jp-pumpkin'].params[0].default).toBe(4)
})

test('过期预设或损坏的已保存步骤保留位置并阻止启动', () => {
  const step = newStep('jp-formation-preset', scripts)
  const saved = workflowSteps([step, null, { script: 'daily', params: {} }])
  expect(saved).toHaveLength(3)
  expect(saved.every(item => stepProblem(item, scripts))).toBe(true)
  step.params.preset_id = 'pf1-old'
  expect(stepProblem(step, scripts)).toBeTruthy()
  step.params.preset_id = 'pf1-hash'
  expect(stepProblem(step, scripts)).toBe('')
})
