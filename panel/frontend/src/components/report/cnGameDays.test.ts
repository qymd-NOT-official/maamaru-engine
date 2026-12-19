import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { gameDaysRemaining } from './eventTimelineModel'

interface GameDayCase {
  id: string
  now: string
  end: string
  expected: number
  why: string
}

// 与后端 tests/test_cn_game_days.py 共用同一份固定北京时间样例。
// 注意单位：后端吃 epoch 秒，这里 Date.parse 出的是毫秒。
const fixturePath = fileURLToPath(
  new URL('../../../../../tests/fixtures/cn_game_days.json', import.meta.url),
)
const cases = JSON.parse(readFileSync(fixturePath, 'utf-8')).cases as GameDayCase[]

describe('国服换日对照题（与后端共用样例）', () => {
  it.each(cases.map((c) => [c.id, c] as const))(
    '%s',
    (_id, c) => {
      expect(
        gameDaysRemaining(Date.parse(c.now), Date.parse(c.end)),
        c.why,
      ).toBe(c.expected)
    },
  )
})
