<script setup lang="ts">
import { computed, inject, reactive, ref, watch, type Ref } from 'vue'
import { api } from '../../api'

const host = inject<{
  enabled: Ref<boolean>, running: Ref<boolean>, changingControl: Ref<boolean>
  control: Ref<'auto' | 'yielding' | 'player'>, handover: () => Promise<void>, pollStatus: () => Promise<void>
}>('delegation')!
const names = { daily: '日课', event: '活动', training: '练级', expedition: '远征' }
type Goal = keyof typeof names
const focus = ref<Goal>('daily')
const choices = reactive({ goals: ['daily', 'expedition'] as Goal[], eventMode: 'extra', eventRuns: 6, loops: 1, yosariTeam: null as number | null, team: 3, chapter: 1, map: 4, floor: 1 })
const plan = ref<Awaited<ReturnType<typeof api.delegatePreview>>>()
const busy = ref(false)
const loading = ref(false)
const notice = ref('')
const selected = computed(() => choices.goals.includes(focus.value))
const held = computed(() => host.control.value !== 'auto' || host.running.value)
const date = new Date().toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' })
const hints = computed(() => ({
  daily: '每日固定事项', event: plan.value?.eventName || '暂无可确认活动',
  training: `合战场 ${choices.chapter}-${choices.map} · ${choices.loops} 圈`, expedition: '收取奖励 · 按常用安排派遣',
}))
const summary = computed(() => {
  const d = plan.value?.details
  if (!d) return []
  const left = plan.value?.progress?.[0]?.remainingMax
  return [d.expedition.join('、'), d.daily.length ? '日课 · 异去' + (left == null ? '开工核对' : left ? '最多再打 ' + left + ' 次' : '已达标') : '',
    ...d.event, ...d.training].filter(Boolean)
})
let revision = 0
async function refresh() {
  if (!host.enabled.value) return
  const current = ++revision
  loading.value = true
  notice.value = ''
  try {
    const preview = await api.delegatePreview(choices)
    if (current === revision) plan.value = preview
  } catch (err) {
    if (current === revision) notice.value = String(err instanceof Error ? err.message : err)
  } finally {
    if (current === revision) loading.value = false
  }
}
watch([choices, host.enabled], refresh, { immediate: true, deep: true })
watch(host.running, running => { if (!running) refresh() })
async function start() {
  if (held.value) return host.handover()
  if (busy.value || loading.value || !plan.value?.ready || notice.value) return
  busy.value = true
  try {
    const result = await api.run('workflow', { workflow_id: 'builtin-delegation', choices, signature: plan.value.signature, limits: plan.value.limits })
    if (!result.ok) throw new Error('未能启动委托')
    await host.pollStatus()
  } catch (err) {
    notice.value = err instanceof Error ? err.message : '未确认委托状态，请刷新'
  } finally { busy.value = false }
}
</script>

<template>
  <section v-if="host.enabled.value" class="delegate" aria-label="今日委托">
    <div class="banner">
      <div>
        <small>今日委托　/　{{ date }}</small>
        <h2>{{ host.control.value === 'player' ? '本丸交给你啦。' : host.running.value ? '麻麻露正在忙。' : choices.goals.length ? '今天安排 ' + choices.goals.length + ' 件事。' : '今天想做什么？' }}</h2>
        <span>{{ held ? '交接完成后，自动操作和排班都会暂停。' : '仅本次有效，原排班照常。' }}</span>
      </div>
      <div class="garden"><img src="../../assets/onigiri.svg" alt="" /></div>
      <button class="start" :disabled="host.changingControl.value || host.control.value === 'yielding' || busy || (!held && (loading || !plan?.ready || !!notice))" @click="start">
        {{ host.control.value === 'player' ? '交还麻麻露' : host.control.value === 'yielding' ? '正在交接…' : host.running.value ? '我要玩' : busy ? '委托中…' : '委托' }}
      </button>
    </div>
      <div v-if="notice || plan?.warnings.length" role="status" class="warn">
        <div v-if="notice">{{ notice }}　<button @click="refresh">重新预览</button></div>
        <div v-for="line in plan?.warnings" :key="line">{{ line }}</div>
      </div>
    <section v-if="!notice && plan?.progress?.length" class="progress-today">
      <div>
        <b>今日进度</b>　<button :disabled="loading" @click="refresh">刷新</button>
        <small>北京时间 4 点换日 · {{ choices.goals.includes('daily') || plan.todayTarget ? '开工前再核对' : '本次不扣已打次数' }}</small>
      </div>
      <div v-for="item in plan.progress" :key="item.label">
        <b>{{ item.label }}</b> · 每日目标 {{ item.target }} 次
        <small v-if="item.confirmed === null">尚未确认 · {{ item.basis }}</small>
        <small v-else>
          已确认 {{ item.confirmed }} 次 · {{ item.remainingMax ? '至多还差 ' + item.remainingMax + ' 次' : '已达标' }}
          · {{ item.last }} {{ item.basis }}
        </small>
      </div>
    </section>
    <div class="side">
      <div class="sheet">
        <h3>交给麻麻露</h3>
        <small>勾选要做的事，点名称看安排</small>
        <div class="list">
          <div v-for="(name, key) in names" :key="key" :class="{ chosen: key === focus }">
            <input v-model="choices.goals" type="checkbox" :value="key" :aria-label="name" :disabled="busy" @change="focus = key" />
            <button :aria-pressed="focus === key" @click="focus = key"><strong>{{ name }}</strong><small>{{ hints[key] }}</small></button>
          </div>
        </div>
      </div>
      <div class="total"><b>本次合计</b><div v-for="line in summary" :key="line">{{ line }}</div>
        <div v-if="summary.length">收尾检查任务角标，有奖励再领</div>
        <button @click="refresh">刷新预览 ↻</button>
      </div>
    </div>
    <div class="sheet main-plan">
      <div class="heading">
        <h3>{{ focus === 'daily' ? '一键日课' : names[focus] }}</h3>
        <small>{{ selected ? '已选' : '未选' }}</small>
        <button :disabled="busy" @click="choices.goals = [focus]">只做{{ names[focus] }} ›</button>
      </div>
      <p v-if="focus === 'daily'">沿用日课的名单和配方。异去今天补到 3 次，{{ plan?.canTotal ? '百鬼补到 6 次，和活动目标合并。' : '其他适配活动最多安排 6 次。' }}</p>
      <label v-if="focus === 'daily' && selected">本次异去
        <select v-model="choices.yosariTeam" class="team">
          <option :value="null">优先原队</option>
          <option v-for="n in 5" :key="n" :value="n">部队{{ n }}</option>
        </select>
      </label>
      <template v-if="focus === 'event'">
        <p>{{ plan?.eventName || '没有确认到唯一开放的适配活动。可取消活动勾选，其他安排照常。' }}</p>
        <label v-if="plan?.canTotal || choices.eventMode === 'today'">活动目标
          <select v-model="choices.eventMode" class="team" aria-label="活动次数计算方式">
            <option value="extra">本次再打</option>
            <option value="today" :disabled="!plan?.canTotal">今天合计</option>
          </select>
        </label>
        <label>{{ plan?.canTotal ? '' : '本次再打' }} <input v-model.number="choices.eventRuns" aria-label="活动次数" type="number" min="1" max="99" /> 次</label>
        <label v-if="plan?.osaka">大阪城地下 <input v-model.number="choices.floor" type="number" min="1" max="99" /> 层</label>
        <p v-if="choices.eventMode === 'today'">只扣本次登录能确认的整圈。漏记时可能多打，最多打「本次合计」所列次数。</p>
        <p v-if="choices.goals.includes('daily')">{{ plan?.canTotal && choices.eventMode === 'extra' ? '和日课还差的次数取较大值，不相加。' : '日课的 6 次已包含在内，两项目标取较大值。' }}</p>
      </template>
      <template v-if="focus === 'training'">
        <p>用当前部队刷合战场，伤势和疲劳按合战场设置处理。</p>
        <label>部队 <select v-model="choices.team"><option v-for="n in 5" :key="n" :value="n">{{ n }}</option></select></label>
        <label>章节 <select v-model="choices.chapter"><option v-for="n in 8" :key="n" :value="n">{{ n }}</option></select></label>
        <label>地图 <select v-model="choices.map"><option v-for="n in 4" :key="n" :value="n">{{ n }}</option></select></label>
        <label>刷 <input v-model.number="choices.loops" type="number" min="1" max="99" /> 圈</label>
      </template>
      <p v-if="focus === 'expedition'">开工先收一次归来奖励。只派常用安排中已启用的队伍，避开演练、出阵和自动排班占用的队伍。</p>
      <small v-if="selected && focus === 'daily' && plan?.choreNotes?.length" class="chore-hint">记录不全时，锻刀、刀解和合成先看游戏日常任务，仍无法确认就跳过。出阵圈数不明时只用现有免费票，可能超过今日目标。</small>
      <ol v-if="selected && plan">
        <li v-for="(line, index) in plan.details[focus]" :key="index">
          {{ line }}
          <small v-if="focus === 'daily' && plan.choreNotes?.[index]">{{ plan.choreNotes[index] }}</small>
        </li>
      </ol>
      <p v-else-if="!selected">勾选「{{ names[focus] }}」即可加入本次委托。</p>
      <div v-if="plan?.details.event.length && focus === 'daily'">{{ plan.details.event[0] }} · 不买票</div>
      <p v-if="choices.goals.includes('daily') || choices.goals.includes('event')" class="note">本次出阵只用现有手形或令牌。活动按玩法设置出阵，不执行日课里的自动编队。</p>

    </div>
  </section>
</template>

<style scoped>
.delegate { display:grid; grid-template-columns:minmax(235px,32%) minmax(0,1fr); gap:16px; color:#213e36; font-size:14px; line-height:1.65; margin-bottom:10px; }
.delegate button { cursor:pointer; background:none; border:0; font:inherit; color:#205840; padding:0; font-weight:650 }
.delegate button:disabled { opacity:.55; cursor:default }
.progress-today { grid-column:1/-1; display:flex; flex-wrap:wrap; gap:10px 24px; padding:0 12px }
.progress-today>div { flex:1 1 250px }
.progress-today button { font-size:13px }
.banner { grid-column:1/-1; display:flex; justify-content:space-between; align-items:center; gap:18px; border-radius:17px; padding:18px 26px; background:#e8f1de; font-size:13px }
.garden { flex:1; max-width:360px; height:103px; background:url('../../assets/delegate-garden.svg') right bottom / contain no-repeat; display:flex; align-items:flex-end; container-type:inline-size }
.garden img { width:17%; margin:0 0 4% 28% }
.delegate .start { background:#205840; color:white; border-radius:12px; padding:12px 18px; min-width:140px; font-size:20px; box-shadow:0 3px #123d2a }
.delegate h2,.delegate h3 { color:inherit; margin:0; font-size:18px; font-weight:700 }
.delegate h2 { font-size:25px; margin:4px 0 }
.delegate small { font-size:13px; color:#49675a; display:block; font-weight:400 }
.sheet { background:#fffefa; border-radius:16px; border:1px solid #d8e3d3; padding:20px 23px }
.list { margin:12px -10px -6px; display:grid; gap:5px }
.list>div { display:flex; align-items:center; gap:10px; padding:10px; border:1px solid transparent; border-radius:10px }
.list .chosen { background:#eef4e6; border-color:#89ad84 }
.list input { accent-color:#205840; width:18px; height:18px; margin:0; flex-shrink:0; cursor:pointer }
.list button { text-align:left; flex:1 }
.list strong { font-size:17px; color:#213e36 }
.list button::before { content:'›'; float:right; margin-top:8px }
.total { padding:14px 6px 0; font-size:13px }
.total button { margin-top:6px }
.heading { display:flex; align-items:center; gap:14px }
.heading small { background:#e9f1df; padding:2px 8px; border-radius:5px }
.heading button { margin-left:auto }
.main-plan p { margin:6px 0 14px; color:#486454 }
.main-plan ol { display:grid; grid-template-columns:repeat(auto-fit,minmax(205px,1fr)); gap:0 20px; padding:0; list-style:none; counter-reset:step }
.main-plan li { padding:10px 0; border-bottom:1px solid #dee6d9; counter-increment:step; font-weight:600 }
.main-plan li::before { content:counter(step,decimal-leading-zero); margin-right:12px; color:#78927c; font:13px monospace }
.main-plan li small { margin-left:28px }
.main-plan .chore-hint { margin:8px 0; color:#825126 }
.main-plan label { display:inline-block; margin:8px 14px 8px 0 }
.main-plan input,.main-plan select { font:inherit; color:inherit; background:white; width:62px; padding:5px; border:1px solid #bdcdb8; border-radius:6px }
.main-plan .note,.warn:not(:empty) { padding:12px; background:#f5f6ed; border-radius:9px; margin:12px 0 0; font-size:13px }
.warn:not(:empty) { grid-column:1/-1; background:#fff2d9; color:#825126; margin:0 }
.main-plan select.team { width:auto }
@media(max-width:800px) {
  .delegate { grid-template-columns:1fr; gap:10px }
  .garden,.list small { display:none }
  .banner,.sheet { padding:14px }
  .delegate h2 { font-size:19px }
  .delegate .start { min-width:88px; padding:10px; font-size:16px }
  .list { grid-template-columns:1fr 1fr; margin:10px 0 0 }
  .list button::before { margin:0 }
  .total { padding:8px 4px }
}
</style>
