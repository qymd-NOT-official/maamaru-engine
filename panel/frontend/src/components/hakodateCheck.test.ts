import { describe, expect, it } from 'vitest'
import { conditions, freshCheck, review, stopReason } from './hakodateCheck'

function ready() {
  const state = freshCheck()
  state.team = '2'
  state.roster = '甲\n乙'
  state.level = '9'
  for (const [key] of conditions) state.answers[key] = 'yes'
  return state
}

describe('函馆单圈', () => {
  it('requires a fresh complete check', () => {
    expect(stopReason(freshCheck())).toBeTruthy()
    expect(stopReason(ready())).toBe('')
  })
  it.each(conditions)('blocks unknown and negative %s', key => {
    const state = ready()
    state.answers[key] = 'no'
    expect(stopReason(state)).toBeTruthy()
    delete state.answers[key]
    expect(stopReason(state)).toBeTruthy()
  })
  it('prioritizes heavy injury', () => {
    const state = freshCheck()
    state.answers.injury = 'heavy'
    expect(stopReason(state)).toContain('重伤')
  })
  it('compares only the same confirmed return', () => {
    const after = { state: ready(), home: '', xp: '100', lost: '0' }
    expect(review(ready(), after)).toContain('未知')
    after.home = 'yes'
    after.state.roster = '乙\n甲'
    expect(review(ready(), after)).toContain('不一致')
    after.state = ready()
    after.xp = ''
    expect(review(ready(), after)).toContain('未知')
    after.xp = '100'
    after.lost = '1'
    expect(review(ready(), after)).toContain('停止')
    after.lost = '0'
    expect(review(ready(), after)).toContain('核对完毕')
  })
})
