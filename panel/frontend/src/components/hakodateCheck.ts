export const conditions = [
  ['map', '日服普通 1-1 函館已通关，本次只手动打一圈'],
  ['ready', '全队在本丸待命'],
  ['injury', '逐振看过生存，全员无伤'],
  ['energy', '全队气力满足本次要求，无疲劳标记'],
  ['gear', '可用刀装槽全部装好，并有适配备用刀装'],
  ['resources', '四资源逐项高于自己确认的底线'],
  ['cost', '没有消耗道具或待处理的确认窗'],
] as const

export type Condition = typeof conditions[number][0]
export type Check = {
  team: string
  roster: string
  level: string
  answers: Partial<Record<Condition, string>>
}

export function freshCheck(): Check {
  return { team: '', roster: '', level: '', answers: {} }
}

function names(value: string) {
  return value.trim().split(/\n/).map(name => name.trim())
}

function whole(value: string, min: number) {
  return /^\d+$/.test(value) && Number.isSafeInteger(Number(value)) && Number(value) >= min
}

export function stopReason(check: Check): string {
  if (check.answers.injury === 'heavy') return '重伤：停止，查看伤员与行军警告。'
  const members = names(check.roster)
  if (!/^[1-4]$/.test(check.team) || members.some(member => !member) || members.length > 6 ||
      new Set(members).size !== members.length) return '确认队号与当前完整名单；同名刀请加可辨识标记。'
  if (!whole(check.level, 1)) return '填写练级刀当前等级。'
  for (const [key, label] of conditions) {
    if (check.answers[key] !== 'yes') return '停止，请核对：' + label
  }
  return ''
}

export type ReturnCheck = {
  home: string
  state: Check
  xp: string
  lost: string
}

export function review(before: Check, after: ReturnCheck): string {
  if (after.state.answers.injury === 'heavy') return '重伤：停止，先查看本丸伤员。'
  if (after.home !== 'yes') return '结果未知：本圈返城或结算未确认。'
  if (after.state.team !== before.team ||
      JSON.stringify(names(after.state.roster)) !== JSON.stringify(names(before.roster))) {
    return '结果未知：返城队号或逐振名单与出门记录不一致。'
  }
  if (!whole(after.xp, 0) || !whole(after.lost, 0) || !whole(after.state.level, Number(before.level))) {
    return '结果未知：请核对本圈经验、返城等级与损失的刀装件数。'
  }
  const summary = '玩家记录：' + names(before.roster)[0] + ' Lv' + before.level + ' → ' + after.state.level +
    '，本圈获得经验 ' + after.xp + '，损失刀装 ' + after.lost + ' 件。'
  const reason = stopReason(after.state)
  if (reason) return summary + ' ' + reason
  if (Number(after.lost) > 0) return summary + ' 停止，请查看刀装损耗。'
  return summary + ' 本圈核对完毕。'
}
