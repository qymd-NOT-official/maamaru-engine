<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api } from '../api'
import type { HonmaruSituation } from '../types'
import { gameStamp, homeMoments } from './homeClockModel'

const now = ref(Date.now())
const situation = ref<HonmaruSituation | null>(null)
const moments = computed(() => homeMoments(situation.value, now.value).map(moment => ({
  ...moment, local: new Date(gameStamp(moment.time)),
})))
const today = computed(() => moments.value.filter(m => m.local.toDateString() === new Date(now.value).toDateString()))
function position(time: string) {
  const [hour, minute] = time.split(':').map(Number)
  return (hour * 60 + minute) / 14.4 + '%'
}
function localTime(date: Date) {
  return date.toTimeString().slice(0, 5)
}
async function loadSituation() {
  now.value = Date.now()
  situation.value = (await api.honmaruSituation('jp').catch(() => null))?.situation ?? null
}
let timer: number
onMounted(() => { timer = window.setInterval(loadSituation, 30000) })
onUnmounted(() => window.clearInterval(timer))
const baseline = ref('')
const dirty = computed(() => !!schedule.value && baseline.value !== JSON.stringify(schedule.value))
const slots = computed(() => {
  const plan = schedule.value
  if (!plan) return []
  const entries = plan.expedition.enabled
    ? plan.expedition.times.filter(Boolean).map(time => ({ time, label: '收远征' })) : []
  if (plan.enabled && plan.time) entries.push({ time: plan.time, label: '一键日课' })
  return entries.sort((a, b) => a.time.localeCompare(b.time))
})
const caption = computed(() => {
  if (!schedule.value) return message.value || '正在读取日服安排…'
  if (!schedule.value.available) return '从启动器打开日服本丸即可设置定时安排'
  const parts = []
  if (schedule.value.enabled) parts.push((schedule.value.time || '待设置时间') + ' 一键日课')
  if (schedule.value.expedition.enabled) parts.push('定时收远征 ' + schedule.value.expedition.times.filter(Boolean).length + ' 次')
  if (schedule.value.expedition.on_return) parts.push('归来即收')
  return (parts.join(' · ') || '未开启定时任务') + (dirty.value ? ' · 尚未保存' : '')
})
const schedule = ref<Awaited<ReturnType<typeof api.jpDailySchedule>>>()
const saving = ref(false)
const message = ref('')

async function refresh() {
  if (saving.value || (dirty.value && !window.confirm('放弃未保存的定时修改并重新读取？'))) return false
  try {
    void loadSituation()
    schedule.value = await api.jpDailySchedule()
    baseline.value = JSON.stringify(schedule.value)
    message.value = ''
    return true
  } catch {
    message.value = '没能读取日服定时安排，请刷新重试。'
    return false
  }
}
onMounted(refresh)
defineExpose({ refresh, caption })

function toggleExpedition() {
  const plan = schedule.value?.expedition
  if (!plan) return
  if (!plan.enabled) plan.times = plan.times.filter(Boolean)
  else if (!plan.times.length) plan.times.push('')
}

async function save() {
  if (!schedule.value) return
  saving.value = true
  try {
    const { enabled, time, expedition } = schedule.value
    schedule.value = await api.saveJpDailySchedule(enabled, time, expedition)
    baseline.value = JSON.stringify(schedule.value)
    message.value = '日服定时安排已保存。'
  } catch (error) {
    message.value = error instanceof Error ? error.message : '保存失败，请重试。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section class="jp-daily-schedule" aria-label="日服定时安排">
    <div v-if="slots.length || moments.length" class="day">
      <div class="tl-mini-meta"><span><i class="is-expedition"></i>本丸近况 <i class="is-task"></i>定时安排</span><time>现在 {{ localTime(new Date(now)) }}</time></div>
      <div class="tl-mini-axis" aria-label="今日时间表，按电脑时间显示">
        <span v-for="hour in [6, 12, 18]" :key="hour" class="tl-mini-grid" :style="{ left: hour / 24 * 100 + '%' }"></span>
        <span v-for="moment in today" :key="moment.key" class="tl-mini-block is-expedition"
          :style="{ left: position(localTime(moment.local)) }" :title="localTime(moment.local) + ' ' + moment.label"></span>
        <span v-for="(slot, index) in slots" :key="index" class="tl-mini-block is-task"
          :style="{ left: position(slot.time) }" :title="slot.time + ' ' + slot.label"></span>
        <span class="tl-mini-now" :style="{ left: position(localTime(new Date(now))) }"></span>
      </div>
      <div class="tl-mini-ticks"><span v-for="h in [0, 6, 12, 18, 24]" :key="h">{{ h }}时</span></div>
      <ol v-if="moments.length" class="agenda" aria-label="本丸预计完成时间">
        <li v-for="moment in moments" :key="moment.key">
          <time>{{ moment.local.getMonth() + 1 }}/{{ moment.local.getDate() }} {{ localTime(moment.local) }}</time>
          {{ moment.label }}<small v-if="moment.done">预计已完成</small>
        </li>
      </ol>
    </div>
    <ol v-if="schedule?.available && slots.length" class="agenda" aria-label="每天的开工顺序">
      <li v-for="(slot, index) in slots" :key="index"><time>{{ slot.time }}</time>{{ slot.label }}</li>
    </ol>
    <form v-if="schedule?.available" @submit.prevent="save">
      <fieldset :disabled="saving">
        <div class="row">
          <label><input v-model="schedule.enabled" type="checkbox">定时一键日课</label>
          <label>开工时间 <input v-model="schedule.time" type="time" required></label>
        </div>
        <p v-if="schedule.last_started_day">上次定时日课 {{ schedule.last_started_day }}</p>
        <div class="row expedition">
          <label><input v-model="schedule.expedition.enabled" type="checkbox" @change="toggleExpedition">定时收远征</label>
          <label><input v-model="schedule.expedition.on_return" type="checkbox">远征归来时收取</label>
          <label v-if="schedule.expedition.enabled || schedule.expedition.on_return">
            <input v-model="schedule.expedition.redispatch" type="checkbox">核对归来部队和原图后再派
          </label>
        </div>
        <template v-if="schedule.expedition.enabled">
          <div class="row slots">
            <div v-for="(_, index) in schedule.expedition.times" :key="index" class="slot">
              <input v-model="schedule.expedition.times[index]" type="time" required :aria-label="`第${index + 1}次收远征时间`">
              <button v-if="schedule.expedition.times.length > 1" type="button" class="secondary"
                :aria-label="`移除第${index + 1}次收远征`" @click="schedule.expedition.times.splice(index, 1)">移除</button>
            </div>
            <button type="button" class="secondary" @click="schedule.expedition.times.push('')">添加时间</button>
          </div>
        </template>
        <p v-if="schedule.expedition.on_return">按日服本丸最新同步的归来时间收取。手动收取或改派后，随本丸数据更新自动调整。没有归来时间时不自动触发。</p>
        <p v-if="schedule.expedition.enabled || schedule.expedition.on_return">遇到日课也要收远征时，只收一次，再派按日课设置执行。</p>
        <p v-if="schedule.expedition.last_slot">上次定时收远征安排 {{ schedule.expedition.last_slot }}</p>
        <p v-if="schedule.expedition.last_return">上次触发收取的归来时间 {{ schedule.expedition.last_return }}（北京时间）</p>
        <div class="row footer">
          <p>请保持启动器运行，按电脑时间打开日服游戏。忙时半小时内补跑，多个待收时段合并一次。</p>
          <button class="primary" type="submit">{{ saving ? '保存中…' : '保存定时安排' }}</button>
        </div>
      </fieldset>
    </form>
    <p v-else-if="schedule">从启动器打开独立的日服本丸，即可设置自动开工。</p>
    <p v-if="dirty" role="status">定时修改尚未保存。</p>
    <p v-else-if="message" role="status">{{ message }}</p>
  </section>
</template>

<style scoped>
.day { margin-bottom: 14px; }
.day .agenda { margin-top: 12px; }
.tl-mini-block { width: 5px; transform: translateX(-50%); }
.agenda { display: flex; flex-wrap: wrap; padding: 0; margin: 0 0 14px; gap: 8px; list-style: none; }
.agenda li { display: flex; align-items: center; gap: 8px; border: 1px solid var(--paper-line); padding: 7px 12px; }
.agenda time { font-weight: 700; font-variant-numeric: tabular-nums; }
.jp-daily-schedule { margin: 12px 0; padding: 16px; border: 1px solid var(--paper-line); background: var(--paper-panel); }
fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
.row { display: flex; align-items: center; flex-wrap: wrap; gap: 12px 20px; }
.expedition, .footer { margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--paper-line); }
.footer p { margin: 0; flex: 1 1 300px; }
.slots { margin-top: 12px; gap: 10px; }
.slot { display: inline-flex; gap: 6px; align-items: center; }
label { display: inline-flex; align-items: center; gap: 8px; }
p { margin: 10px 0 0; color: var(--ink-dim); line-height: 1.55; }
@media (max-width: 600px) { .jp-daily-schedule { padding: 10px; } }
</style>
