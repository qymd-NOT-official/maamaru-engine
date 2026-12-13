import type { ScriptInfo } from './types'

const listEntries = [
  { key: '$repair-list', field: 'repair_blacklist', label: '手入黑名单', icon: 'repair-tools.png' },
  { key: '$dismantle-list', field: 'dismantle_whitelist', label: '刀解白名单', icon: 'dismantle.png' },
  { key: '$wishlist', field: 'sword_wishlist', label: '心愿刀名单', icon: 'sword-wishlist.svg' },
] as const

export type ListKey = typeof listEntries[number]['field']

export function serverFeatures(server?: string) {
  const jp = server === 'jp'
  return {
    daily: jp ? 'jp-daily' : 'daily',
    sortie: jp ? 'jp-sortie' : 'sortie',
    workflow: jp ? 'jp-workflow' : 'workflow',
    lists: listEntries.filter(entry => !jp || entry.field === 'repair_blacklist'),
    activityPlanning: !jp,
    resourceForecast: !jp,
    resourceBudgets: !jp,
    schedule: jp ? 'clock' : 'conductor',
    dailySource: jp ? 'script' : 'workflow',
    workflowEndActions: !jp,
  } as const
}

const groups = [
  { label: '日常配置', tasks: ['daily'] },
  { label: '出阵配置', tasks: ['raid', 'pumpkin', 'edocastle', 'hanafuda', 'sortie', 'yosari', 'hyakki', 'kyouka', 'osaka', 'sakura', 'practice'] },
  { label: '后勤配置', tasks: ['expedition', 'expedition-collect', 'smith', 'sugar', 'snapshot', 'forge', 'repair', 'dismantle', 'compose', 'union', 'duty'] },
  { label: '其他配置', tasks: [] },
]

export function groupScripts(scripts: Record<string, ScriptInfo>) {
  const result = groups.map(group => ({ label: group.label, entries: [] as [string, ScriptInfo][] }))
  for (const [key, info] of Object.entries(scripts)) {
    const task = key.replace(/^jp-/, '')
    if (task === 'workflow') continue
    const index = groups.findIndex(group => group.tasks.includes(task))
    result[index < 0 ? result.length - 1 : index].entries.push([key, info])
  }
  return result.filter(group => group.entries.length)
}
