import type { TrainingOverviewResponse, TrainingHistoryResponse, InternalAffairsResponse, DropStatsResponse, ForgeHistoryResponse, EventPointsListResponse, EventPointsTimelineResponse, SwordJournalResponse } from './types'
import type { EventGoalResult, EventTimelineReport, EventsCalendar, FlowBuiltinDef, FlowLabFlow, FlowStep, FlowStepDef, FlowTestResult, HomeLayout, HomeLayoutEntry, Incident, LedgerImportPreview, LedgerOnboarding, ManualInventory, ManualSession, PlanningReport, ResourceLedger, ScriptInfo, ScriptParams, ScriptsResponse, SwordAnnotationBody, SwordArchiveAnnotation, SwordArchiveResponse, SwordInventoryResponse, TemplateLabAdoptResult, TemplateLabCaptureResult, TemplateLabCodeRoi, TemplateLabCropResult, TemplateLabDraft, TemplateLabOcrTestResult, TemplateLabRectXyxy, TemplateLabRoi, TemplateLabSession, TemplateLabStatus, TemplateLabVerifyResult, WorkflowNodeDef, WorkflowPreset } from './types'
import type { DailyReport, InboxWatchSettings, InboxWatchStatus, JpListenerStatus } from './types'
import type { EventBriefingResponse, BriefingFormationSaveBody, EventGuideEntry } from './types'

import type { HonmaruHomeData, HonmaruProfile, HonmaruNote, HonmaruSituation, WorkflowIdentity } from './types'
import type { CustomFormation, CustomFormationDraft, HonmaruFormationProfile } from './types'
import type { ExpeditionSchedule, DayTimeline, DayBooking, DayScheduleBlock } from './types'

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init)
  const body = await response.json()
  if (!response.ok) throw new Error(body.detail || body.error || body.reason || `请求失败（${response.status}）`)
  return body as T
}

async function optionalRecord<T>(url: string): Promise<T | null> {
  const response = await fetch(url)
  const body = await response.json()
  if (response.status === 404 && body.detail !== 'Not Found') return null
  if (!response.ok) throw new Error(body.detail || `请求失败（${response.status}）`)
  return body as T
}

type JpExpeditionSchedule = {
  enabled: boolean
  on_return: boolean
  redispatch: boolean
  times: string[]
  last_slot?: string | null
  last_return?: string | null
}
type JpDailySchedule = {
  enabled: boolean
  time: string
  available: boolean
  last_started_day?: string | null
  expedition: JpExpeditionSchedule
}

const workshopUrl = (path: string, server: string) => server === 'jp' ? path + '?server=jp' : path

export const api = {
  delegatePreview: (options: ScriptParams) => request<{
    ready: boolean; signature: string; eventName: string; osaka: boolean
    canTotal: boolean; todayTarget: number | null
    choreNotes: string[]
    limits: Record<string, unknown>
    progress: Array<{
      label: string; target: number; confirmed: number | null; remainingMax: number | null
      basis: string; last: string | null
    }>
    details: Record<string, string[]>; warnings: string[]
  }>('/api/delegation/preview', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options),
  }),
  playerControl: (hold: boolean) => request<{ player_control: 'auto' | 'yielding' | 'player' }>('/api/scripts/player-control', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hold }),
  }),
  inboxWatch: () => request<InboxWatchStatus>('/api/inbox-watch'),
  saveInboxWatch: (settings: InboxWatchSettings) => request<{settings: InboxWatchSettings}>('/api/inbox-watch', {
    method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(settings),
  }),
  trainingOverview: (server = '') => optionalRecord<TrainingOverviewResponse>(`/api/data/training/overview${server ? `?server=${server}` : ''}`),
  trainingHistory: (id: number, server = '') => optionalRecord<TrainingHistoryResponse>(`/api/data/training/history/${id}${server ? `?server=${server}` : ''}`),
  internalAffairs: (server = '') => optionalRecord<InternalAffairsResponse>(`/api/data/training/internal-affairs${server ? `?server=${server}` : ''}`),
  dropStats: (days: number, server = '') => request<DropStatsResponse>(`/api/data/drop-stats?days=${days}&server=${server}`),
  forgeHistory: (days: number, server = '') => request<ForgeHistoryResponse>(`/api/data/forge-history?days=${days}&server=${server}`),
  eventPointsList: () => request<EventPointsListResponse>('/api/data/event-points'),
  eventPoints: (id: string) => request<EventPointsTimelineResponse>(`/api/data/event-points?event_id=${encodeURIComponent(id)}`),
  swordJournal: (id: number, server = '') => optionalRecord<SwordJournalResponse>(`/api/data/sword-journal/${id}?server=${server}`),
  honmaruHome: (server = '') => request<HonmaruHomeData>(`/api/honmaru-home?server=${server}`),
  honmaruSituation: (server = '') => request<{ situation: HonmaruSituation | null }>(`/api/honmaru-home/situation?server=${server}`),
  refreshHonmaruSituation: (server = '') => request<{ situation: HonmaruSituation | null }>(`/api/honmaru-home/situation/refresh?server=${server}`, { method: 'POST' }),
  saveHonmaruProfile: (profile: HonmaruProfile, server = '') => request<{ profile: HonmaruProfile }>(`/api/honmaru-home/profile?server=${server}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(profile),
  }),
  saveHonmaruNote: (body: string, id?: string, server = '') => request<{ note: HonmaruNote }>(`/api/honmaru-home/notes${id ? `/${encodeURIComponent(id)}` : ''}?server=${server}`, {
    method: id ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ body }),
  }),
  appMode: () => request<{ mode: 'automation' | 'ledger' | 'jp'; automation_enabled: boolean }>('/api/app-mode'),
  jpDailySchedule: () => request<JpDailySchedule>('/api/jp-daily-schedule'),
  saveJpDailySchedule: (enabled: boolean, time: string, expedition?: JpExpeditionSchedule) => request<JpDailySchedule>('/api/jp-daily-schedule', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled, time, expedition: expedition && {
      enabled: expedition.enabled, on_return: expedition.on_return,
      redispatch: expedition.redispatch, times: expedition.times,
    } }),
  }),
  scripts: (server = '') => request<ScriptsResponse>(`/api/scripts${server ? `?server=${encodeURIComponent(server)}` : ''}`),
  gameplaySettings: (script: string) => request<{ info: ScriptInfo; params: ScriptParams }>(`/api/gameplay-settings/${encodeURIComponent(script)}`),
  saveGameplaySettings: (script: string, params: ScriptParams, server = '') => request<{ params: ScriptParams }>(workshopUrl(`/api/gameplay-settings/${encodeURIComponent(script)}`, server), {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ params }),
  }),
  dayTimeline: () => request<DayTimeline>('/api/day-timeline'),
  /** 切今天这一班跑不跑：willRun=true 时排班关着会记 forced 单独跑 */
  setDayExpeditionSlot: (key: string, willRun: boolean) => request<{ ok: boolean }>('/api/day-timeline/expedition-slot', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key, will_run: willRun }),
  }),
  /** 采纳一条远征建议：那班记 forced（排班关着也单独跑），绝不自动执行 */
  expeditionSettings: (code: string) => request<{ rewards: Record<string, number>; formations: Record<string, Array<{formation_id: string; formation_name: string; formation_signature: string}>> }>(`/api/day-timeline/expedition-settings/${encodeURIComponent(code)}`),
  configureDayExpedition: (body: Record<string, unknown>) => request<{ok: boolean}>('/api/day-timeline/expedition-adopt', { method: 'PUT', body: JSON.stringify(body) }),
  adoptDayExpeditionSuggestion: (teamNo: number, mapCode: string, startMin: number, formationId?: string, formationSignature?: string) => request<{ ok: boolean; expeditions: DayTimeline['expeditions']; expedition_suggestions: DayTimeline['expedition_suggestions']; expedition_help: DayTimeline['expedition_help']; expedition_advice_note: string | null }>('/api/day-timeline/expedition-adopt', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ team_no: teamNo, map_code: mapCode, start_min: startMin, formation_id: formationId, formation_signature: formationSignature }),
  }),
  /** 记住远征建议偏好：可丢的队伍各派几次 + 哪些队可以丢（长期，换日不重置） */
  setExpeditionHelpPrefs: (roundsPerTeam: number, availableTeams: number[]) => request<{ ok: boolean; expedition_help: DayTimeline['expedition_help'] }>('/api/expedition-help-prefs', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rounds_per_team: roundsPerTeam, available_teams: availableTeams }),
  }),
  setExpeditionTeamFormations: (teamFormations: Record<string, string>) => request('/api/expedition-help-prefs', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ team_formations: teamFormations }),
  }),
  setExpeditionResourceFocus: (resourceFocus: string) => request('/api/expedition-help-prefs', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ resource_focus: resourceFocus }),
  }),
  /** 自动送修行：扫地遇「修行启程」申请直接点确认送走（每次烧一套修行道具），默认关 */
  trainingAutoSend: () => request<{ enabled: boolean }>('/api/training-auto-send'),
  setTrainingAutoSend: (enabled: boolean) => request<{ ok: boolean; enabled: boolean }>('/api/training-auto-send', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }),
  }),
  saveDayRaidPlan: (blocks: DayScheduleBlock[]) => request<{ booking: DayBooking }>('/api/day-timeline/raid-plan', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ blocks }),
  }),
  /** 保存今日时段表并当场开启大总管：保存即 armed */
  saveDaySchedule: (blocks: DayScheduleBlock[], raidWorkflowId?: string) => request<{ conductor: DayTimeline['conductor']; booking: DayTimeline['booking'] }>('/api/day-timeline/schedule', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ blocks, raid_workflow_id: raidWorkflowId }),
  }),
  executeToday: () => request<{ ok: boolean; message: string }>('/api/today/execute', { method: 'POST' }),
  resumeDayRaid: (runId: string, finishedRound: boolean) => request<{ ok: boolean }>('/api/day-conductor/resume-raid', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ run_id: runId, finished_round: finishedRound }),
  }),
  setDayConductor: (enabled: boolean, workflowId?: string) => request<{ conductor: DayTimeline['conductor'] }>('/api/day-conductor', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled, workflow_id: workflowId }),
  }),
  settings: (server = '') => request<{ params?: Record<string, ScriptParams>; theme?: string; backdrop?: string; scenery?: string; companion?: string }>(`/api/saved-settings${server ? `?server=${encodeURIComponent(server)}` : ''}`),
  saveCompanion: (companion: string, server = '') => request<{ ok: boolean }>(`/api/saved-settings${server ? `?server=${encodeURIComponent(server)}` : ''}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ companion }),
  }),
  saveScenery: (scenery: string, server = '') => request<{ ok: boolean }>(`/api/saved-settings${server ? `?server=${encodeURIComponent(server)}` : ''}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scenery }),
  }),
  saveSettings: (params: Record<string, ScriptParams>, server = '') => request<{ ok: boolean }>(`/api/saved-settings${server ? `?server=${encodeURIComponent(server)}` : ''}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ params }),
  }),
  saveTheme: (theme: string, server = '') => request<{ ok: boolean }>(`/api/saved-settings${server ? `?server=${encodeURIComponent(server)}` : ''}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ theme }),
  }),
  saveBackdrop: (backdrop: string, server = '') => request<{ ok: boolean }>(`/api/saved-settings${server ? `?server=${encodeURIComponent(server)}` : ''}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ backdrop }),
  }),
  run: (script: string, params: ScriptParams, server = '') => request<{ ok: boolean; run_id?: string; workflow?: WorkflowIdentity | null }>(`/api/scripts/run${server ? `?server=${server}` : ''}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ script, params }),
  }),
  honmaruProfile: (server = '') => request<HonmaruFormationProfile>(`/api/data/honmaru-profile?server=${server}`),
  clientInventory: (server = '') => request<import('./types').ClientInventory>(`/api/data/client-inventory?server=${server}`),
  customFormations: (server = '') => request<{ formations: CustomFormation[] }>(`/api/custom-formations?server=${server}`),
  saveCustomFormation: (record: CustomFormationDraft, id?: string, server = '') => request<{ ok: boolean; formation: CustomFormation }>(`/api/custom-formations${id ? `/${encodeURIComponent(id)}` : ''}?server=${server}`, {
    method: id ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(record),
  }),
  deleteCustomFormation: (id: string, server = '') => request<{ ok: boolean }>(`/api/custom-formations/${encodeURIComponent(id)}?server=${server}`, { method: 'DELETE' }),
  stop: (server = '') => request<{ ok: boolean }>(`/api/scripts/stop${server ? `?server=${server}` : ''}`, { method: 'POST' }),
  stopToday: () => request<{ ok: boolean; message: string }>('/api/today/stop', { method: 'POST' }),
  stopExpeditions: () => request<{ ok: boolean; message: string }>('/api/expedition-stop', { method: 'POST' }),
  workflows: (server = '') => request<{ presets: WorkflowPreset[] }>(workshopUrl('/api/workflows', server)),
  cancelWorkflowWait: (id: string) => request<{ ok: boolean }>(`/api/workflows/waits/${encodeURIComponent(id)}/cancel`, { method: 'POST' }),
  resumeWorkflowBreakpoint: () => request<{ ok: boolean; run_id?: string; reason?: string }>('/api/workflows/breakpoint/resume', { method: 'POST' }),
  dismissWorkflowBreakpoint: () => request<{ ok: boolean }>('/api/workflows/breakpoint', { method: 'DELETE' }),
  homeLayout: (server = '') => request<HomeLayout>(workshopUrl('/api/home-layout', server)),
  saveHomeLayout: (order: string[], hidden: string[], server = '') => request<{ ok: boolean; entries: HomeLayoutEntry[] }>(workshopUrl('/api/home-layout', server), {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ order, hidden }),
  }),
  workflowNodes: (server = '') => request<{ nodes: WorkflowNodeDef[] }>(workshopUrl('/api/workflows/nodes', server)),
  createWorkflow: (preset: Omit<WorkflowPreset, 'id'>, server = '') => request<{ ok: boolean; id?: string }>(workshopUrl('/api/workflows', server), {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(preset),
  }),
  updateWorkflow: (preset: WorkflowPreset, server = '') => request<{ ok: boolean; preset: WorkflowPreset }>(workshopUrl(`/api/workflows/${encodeURIComponent(preset.id)}`, server), {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(preset),
  }),
  deleteWorkflow: (id: string, server = '') => request<{ ok: boolean }>(workshopUrl(`/api/workflows/${encodeURIComponent(id)}`, server), { method: 'DELETE' }),
  dashboard: () => request<any>('/api/dashboard'),
  dataSummary: (days = 30) => request<any>(`/api/data/summary?days=${days}`),
  swordInventory: () => request<SwordInventoryResponse>('/api/data/sword-inventory/latest'),
  swordArchive: (server = '') => request<SwordArchiveResponse>(`/api/data/sword-archive?server=${server}`),
  saveSwordAnnotation: (body: SwordAnnotationBody, server = '') => request<{ ok: boolean; annotation: SwordArchiveAnnotation }>(`/api/data/sword-archive/annotations?server=${server}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }),
  revokeSwordAnnotation: (id: number, server = '') => request<{ ok: boolean }>(`/api/data/sword-archive/annotations/${id}?server=${server}`, { method: 'DELETE' }),
  resourceLedger: (days = 7, server = '') => request<ResourceLedger>(`/api/data/resource-ledger?days=${days}${server ? `&server=${server}` : ''}`),
  resourceLedgerRange: (from: number, to: number, server = '') => request<ResourceLedger>(`/api/data/resource-ledger?from=${from}&to=${to}&server=${server}`),
  dailyReport: (date = '', server = '') => {
    const params = new URLSearchParams()
    if (date) params.set('date', date)
    if (server) params.set('server', server)
    const qs = params.toString()
    return request<DailyReport>(`/api/daily_report${qs ? `?${qs}` : ''}`)
  },
  ledgerOnboarding: () => request<LedgerOnboarding>('/api/data/ledger-onboarding'),
  gameInventoryResult: () => request<{ result: { run_id: string; payload: { records: string; ocr: string; resources: Record<string, number> } } | null }>('/api/data/game-inventory'),
  updateLedgerOnboarding: (action: 'start' | 'advance' | 'complete' | 'dismiss', step?: 2 | 3) => request<LedgerOnboarding & { ok: boolean }>('/api/data/ledger-onboarding', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action, step }),
  }),
  ledgerExport: async (format: 'xlsx' | 'csv') => {
    const response = await fetch(`/api/data/ledger-export?format=${format}`)
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      throw new Error(body.detail || body.error || body.reason || `导出失败（${response.status}）`)
    }
    const disposition = response.headers.get('Content-Disposition') || ''
    const matched = disposition.match(/filename\*=UTF-8''([^;]+)/i)
    return { blob: await response.blob(), filename: matched ? decodeURIComponent(matched[1]) : `maamaru-ledger.${format}` }
  },
  previewLedgerImport: (file: File) => request<LedgerImportPreview>(`/api/data/ledger-import/preview?filename=${encodeURIComponent(file.name)}`, {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
  }),
  applyLedgerImport: (previewId: string, acceptConflicts: boolean) => request<{ ok: boolean; imported: number; duplicates: number; conflicts: number; backup: string | null }>('/api/data/ledger-import/apply', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ preview_id: previewId, accept_conflicts: acceptConflicts }),
  }),
  jpListenerStatus: () => request<JpListenerStatus>('/api/jp-listener/status'),
  jpClickProbe: (action?: 'prepare' | 'start' | 'immediate' | 'background' | 'screenoff' | 'cancel', point?: { x: number; y: number }) => request<{ state?: string; image?: string; detail?: string; click_sent?: boolean; input_attempted?: boolean; picture_changed?: boolean; steps?: { stage: string; seconds: number }[] }>(`/api/jp-click-probe${action ? `/${action}` : ''}`, action ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(point || {}) } : undefined),
  jpBrowserProbe: (start = false) => request<{ state: string; successful_frames?: number; failed_frames?: number; changed_frames?: number; near_black_frames?: number; last_error?: string }>('/api/jp-browser-probe', start ? { method: 'POST' } : undefined),
  jpListenerStart: () => request<JpListenerStatus>('/api/jp-listener/start', { method: 'POST' }),
  jpListenerStop: () => request<{ state: string }>('/api/jp-listener/stop', { method: 'POST' }),
  manualInventory: (limit = 200) => request<{ schema_version: number; items: ManualInventory[] }>(`/api/data/manual-inventory?limit=${limit}`),
  addManualInventory: (resources: Record<string, number>, observedAt?: number) => request<{ ok: boolean; snapshot: ManualInventory }>('/api/data/manual-inventory', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ resources, observed_at: observedAt }),
  }),
  updateManualInventory: (id: number, resources: Record<string, number>, observedAt: number) => request<{ ok: boolean; snapshot: ManualInventory }>(`/api/data/manual-inventory/${id}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ resources, observed_at: observedAt }),
  }),
  deleteManualInventory: (id: number) => request<{ ok: boolean }>(`/api/data/manual-inventory/${id}`, { method: 'DELETE' }),
  manualSessions: (limit = 200, fromTs?: number, toTs?: number) => request<{ schema_version: number; items: ManualSession[] }>(`/api/data/manual-sessions?limit=${limit}${fromTs == null ? '' : `&from_ts=${fromTs}`}${toTs == null ? '' : `&to_ts=${toTs}`}`),
  addManualSession: (value: { script: string; started_at: number; ended_at: number; loops: number; note?: string }) => request<{ ok: boolean; item: ManualSession }>('/api/data/manual-sessions', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  updateManualSession: (id: number, value: { script: string; started_at: number; ended_at: number; loops: number; note?: string }) => request<{ ok: boolean; item: ManualSession }>(`/api/data/manual-sessions/${id}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  deleteManualSession: (id: number) => request<{ ok: boolean }>(`/api/data/manual-sessions/${id}`, { method: 'DELETE' }),
  dataEvents: (limit = 100, beforeId?: number, fromTs?: number, toTs?: number, server = '') => request<{ schema_version: number; items: any[]; has_more: boolean; next_cursor: number | null }>(`/api/data/events?server=${server}&limit=${limit}${beforeId == null ? '' : `&before_id=${beforeId}`}${fromTs == null ? '' : `&from_ts=${fromTs}`}${toTs == null ? '' : `&to_ts=${toTs}`}`),
  dataRuns: (limit = 20, beforeStartedAt?: number, fromTs?: number, toTs?: number, status?: string, server = '', script = '') => request<{ schema_version: number; items: any[]; has_more: boolean; next_cursor: number | null }>(`/api/data/runs?server=${server}&limit=${limit}${beforeStartedAt == null ? '' : `&before_started_at=${beforeStartedAt}`}${fromTs == null ? '' : `&from_ts=${fromTs}`}${toTs == null ? '' : `&to_ts=${toTs}`}${status ? `&status=${encodeURIComponent(status)}` : ''}${script ? `&script=${encodeURIComponent(script)}` : ''}`),
  attachRunInventory: (runId: string) => request<{ ok: boolean; run: any }>(`/api/data/runs/${encodeURIComponent(runId)}/attach-inventory`, { method: 'POST' }),
  deleteRun: (runId: string) => request<{ ok: boolean }>(`/api/data/runs/${encodeURIComponent(runId)}`, { method: 'DELETE' }),
  humanReports: () => request<{ schema_version: number; items: any[]; inventory_gaps: any[] }>('/api/data/human-reports?limit=500'),
  addHumanReport: (value: any) => request<{ ok: boolean; item: any }>('/api/data/human-reports', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  addHumanReportBatch: (value: any) => request<{ ok: boolean; items: any[]; group_id: string }>('/api/data/human-reports/batch', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  updateHumanReport: (id: number, value: any) => request<{ ok: boolean; item: any }>(`/api/data/human-reports/${id}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  updateHumanReportGroup: (groupId: string, value: any) => request<{ ok: boolean; items: any[]; group_id: string }>(`/api/data/human-reports/group/${encodeURIComponent(groupId)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  deleteHumanReport: (id: number) => request<{ ok: boolean }>(`/api/data/human-reports/${id}`, { method: 'DELETE' }),
  deleteHumanReportGroup: (groupId: string) => request<{ ok: boolean }>(`/api/data/human-reports/group/${encodeURIComponent(groupId)}`, { method: 'DELETE' }),
  planning: (server = '') => request<PlanningReport>(`/api/planning?server=${server}`),
  addPlanningGoal: (value: { resource?: string; goal_mode?: 'amount_target' | 'deadline_target'; kind?: 'fragment'; fragment?: string; target?: number; deadline?: string; note?: string }, server = '') => request<{ ok: boolean; goal: any }>(`/api/planning/goals?server=${server}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  deletePlanningGoal: (id: number, server = '') => request<{ ok: boolean }>(`/api/planning/goals/${id}?server=${server}`, { method: 'DELETE' }),
  events: () => request<EventsCalendar>('/api/events'),
  eventsTimeline: () => request<EventTimelineReport>('/api/events/timeline'),
  saveEventEstimate: (event: string, keysPerRun: number) => request<{ ok: boolean }>('/api/planning/event-estimate', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ event, keys_per_run: keysPerRun }),
  }),
  saveEventTarget: (event: string, target: number) => request<{ ok: boolean }>('/api/planning/event-target', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ event, target }),
  }),
  addEventGoal: (event: string, target?: number) => request<EventGoalResult>('/api/planning/event-goals', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ event, ...(target == null ? {} : { target }) }),
  }),
  addGameplayGoal: (value: Record<string, unknown>) => request<{ ok: boolean; goal: any; estimate: any }>('/api/planning/gameplay-goal', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  logs: (limit = 200, server = '') => request<{ logs: any[] }>(`/api/logs?limit=${limit}&server=${server}`),
  logsForRun: (runId: string, limit = 3000, server = '') => request<{ logs: any[] }>(`/api/logs?run_id=${encodeURIComponent(runId)}&limit=${limit}&server=${server}`),
  logStreamUrl: (server: string) => `/api/logs/stream?server=${server}`,
  configLists: (server = '') => request<Record<string, string[]>>(`/api/config-lists${server ? `?server=${encodeURIComponent(server)}` : ''}`),
  swords: () => request<{ swords: Array<{ id: string; name: string; name_zh: string; type: string }> }>('/api/swords'),
  /** 活动开幕参谋：平铺活动字段 + 敌方快枪开关，简报由国服刀帐现场生成 */
  eventBriefing: (event: Record<string, unknown>, enemyFastSpear = false) => request<EventBriefingResponse>('/api/event-briefing', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...event, enemy_fast_spear: enemyFastSpear }),
  }),
  /** 参谋攻略库：表单顶部「选活动/地图」下拉的数据源；文件坏了后端会 500 如实报 */
  eventBriefingGuide: () => request<{ entries: EventGuideEntry[] }>('/api/event-briefing/guide'),
  /** 参谋编队候选存成部队预设：候选回刀帐认人是后端的事，认不齐会如实拒绝 */
  saveBriefingFormation: (value: BriefingFormationSaveBody) => request<{ ok: boolean; formation: CustomFormation; overwritten: boolean }>('/api/event-briefing/formation', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  saveConfigLists: (value: Record<string, string[]>, server = '') => request<{ ok: boolean }>(`/api/config-lists${server ? `?server=${encodeURIComponent(server)}` : ''}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  emulatorConfig: () => request<{ adb_address: string; default_address: string; adb_path: string; performance_mode: 'fast' | 'eco' }>('/api/emulator-config'),
  saveEmulatorConfig: (value: { adb_address: string; performance_mode?: string }) => request<{ ok: boolean; adb_address: string; performance_mode: string }>('/api/emulator-config', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  expeditionSchedule: () => request<ExpeditionSchedule>('/api/expedition-schedule'),
  saveExpeditionSchedule: (value: any) => request<{ ok: boolean }>('/api/expedition-schedule', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  pauseExpeditions: (minutes: number) => request<{ ok: boolean; paused_until: string }>('/api/expedition-pause', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ minutes }),
  }),
  botConfig: () => request<any>('/api/bot-config'),
  qqStatus: () => request<any>('/api/qq-status'),
  saveBotConfig: (value: any) => request<any>('/api/bot-config', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  incidents: () => request<{ items: Incident[]; unread: number }>('/api/incidents'),
  ackIncident: (code: string) => request<{ ok: boolean }>(`/api/incidents/${encodeURIComponent(code)}/ack`, { method: 'POST' }),
  resolveIncident: (code: string) => request<{ ok: boolean }>(`/api/incidents/${encodeURIComponent(code)}/resolve`, { method: 'POST' }),
  templateLabStatus: () => request<TemplateLabStatus>('/api/template-lab/status'),
  templateLabCapture: (count: number, intervalMs: number, memo = '') => request<TemplateLabCaptureResult>('/api/template-lab/capture', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ count, interval_ms: intervalMs, memo }),
  }),
  templateLabSessions: () => request<{ sessions: TemplateLabSession[] }>('/api/template-lab/sessions'),
  templateLabSessionMemo: (session: string, memo: string) => request<{ ok: boolean; memo: string | null }>('/api/template-lab/session-memo', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session, memo }),
  }),
  templateLabFrameUrl: (session: string, idx: number) => `/api/template-lab/frame?session=${encodeURIComponent(session)}&idx=${idx}`,
  templateLabDraftUrl: (name: string) => `/api/template-lab/draft?name=${encodeURIComponent(name)}`,
  templateLabCrop: (value: { session: string; frame: number; x: number; y: number; w: number; h: number; name: string }) => request<TemplateLabCropResult>('/api/template-lab/crop', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  templateLabDrafts: () => request<{ drafts: TemplateLabDraft[] }>('/api/template-lab/drafts'),
  templateLabVerify: (draft: string, sessions: string[], threshold: number) => request<TemplateLabVerifyResult>('/api/template-lab/verify', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ draft, sessions, threshold }),
  }),
  templateLabAdopt: (draft: string, target: string) => request<TemplateLabAdoptResult>('/api/template-lab/adopt', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ draft, target }),
  }),
  templateLabRois: () => request<{ rois: TemplateLabRoi[] }>('/api/template-lab/rois'),
  templateLabSaveRoi: (value: { name: string; x: number; y: number; w: number; h: number }) => request<{ ok: boolean; roi: TemplateLabRoi }>('/api/template-lab/rois', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  templateLabDeleteRoi: (name: string) => request<{ ok: boolean }>(`/api/template-lab/rois/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  templateLabOcrTest: (name: string, sessions: string[]) => request<TemplateLabOcrTestResult>('/api/template-lab/ocr-test', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, sessions }),
  }),
  templateLabOcrTestRect: (rect: TemplateLabRectXyxy, sessions: string[]) => request<TemplateLabOcrTestResult>('/api/template-lab/ocr-test', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rect, sessions }),
  }),
  templateLabCodeRois: () => request<{ rois: TemplateLabCodeRoi[] }>('/api/template-lab/code-rois'),
  templateLabSaveCodeRoi: (id: string, rect: TemplateLabRectXyxy) => request<{ ok: boolean; roi: TemplateLabCodeRoi }>('/api/template-lab/code-rois', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, rect }),
  }),
  templateLabDeleteCodeRoi: (id: string) => request<{ ok: boolean }>(`/api/template-lab/code-rois/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  flowLabFlows: () => request<{ flows: FlowLabFlow[]; warnings: string[] }>('/api/flow-lab/flows'),
  flowLabCreateFlow: (value: { name: string; steps: FlowStep[] }) => request<{ ok: boolean; flow: FlowLabFlow }>('/api/flow-lab/flows', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }),
  flowLabUpdateFlow: (flow: FlowLabFlow) => request<{ ok: boolean; flow: FlowLabFlow }>(`/api/flow-lab/flows/${encodeURIComponent(flow.id)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: flow.name, steps: flow.steps }),
  }),
  flowLabDeleteFlow: (id: string) => request<{ ok: boolean }>(`/api/flow-lab/flows/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  flowLabDuplicateFlow: (id: string) => request<{ ok: boolean; flow: FlowLabFlow }>(`/api/flow-lab/flows/${encodeURIComponent(id)}/duplicate`, { method: 'POST' }),
  flowLabCopyFlow: (id: string) => request<{ ok: boolean; flow: FlowLabFlow }>(`/api/flow-lab/flows/${encodeURIComponent(id)}/copy`, { method: 'POST' }),
  flowLabSteps: () => request<{ steps: FlowStepDef[]; builtins: FlowBuiltinDef[] }>('/api/flow-lab/steps'),
  flowLabTemplates: () => request<{ templates: string[] }>('/api/flow-lab/templates'),
  flowLabTemplateImageUrl: (path: string) => `/api/flow-lab/template-image?path=${encodeURIComponent(path)}`,
  flowLabRois: () => request<{ rois: TemplateLabRoi[] }>('/api/flow-lab/rois'),
  flowLabTestStep: (step: FlowStep) => request<FlowTestResult>('/api/flow-lab/test-step', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ step }),
  }),
}
