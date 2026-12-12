import { describe, expect, it } from 'vitest'
import { simulateStep } from './jpWorkflow'

describe('日服离线积木', () => {
  it('stops on an unlisted node even when the fixture says success', () => {
    expect(simulateStep({ type: 'login', params: { outcome: 'ok' } }).ok).toBe(false)
  })
  it.each([{ outcome: 'ok' }, { restart: 'true', outcome: 'ok' }, { restart: false, extra: true, outcome: 'ok' }])(
    'stops on missing or incompatible task parameters', params => {
      expect(simulateStep({ type: 'jp-duty', params }).ok).toBe(false)
    })
  it.each(['unknown', 'invalid', 'fail'])('halts for fixture %s', outcome => {
    expect(simulateStep({ type: 'jp-inbox-scan', params: { outcome } }).ok).toBe(false)
  })
  it('reflects the configured action in the simulated result', () => {
    expect(simulateStep({ type: 'jp-expedition-collect', params: { outcome: 'ok', redispatch: true } }).message).toContain('原队再派')
  })
})
