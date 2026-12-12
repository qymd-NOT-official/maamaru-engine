<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api'

const emit = defineEmits<{ configure: [] }>()
const schedule = ref<Awaited<ReturnType<typeof api.jpDailySchedule>>>()
const saving = ref(false)
const message = ref('')

onMounted(async () => {
  try {
    schedule.value = await api.jpDailySchedule()
  } catch {
    message.value = '没能读取日服定时安排，请重新打开规划页。'
  }
})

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
    message.value = '日服定时安排已保存。'
  } catch (error) {
    message.value = error instanceof Error ? error.message : '保存失败，请重试。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section class="jp-daily-schedule" aria-labelledby="jp-daily-schedule-title">
    <header>
      <h2 id="jp-daily-schedule-title">日服定时安排</h2>
      <button class="secondary" type="button" @click="emit('configure')">调整日课项目</button>
    </header>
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
          <button class="primary" type="submit">{{ saving ? '保存中…' : '保存安排' }}</button>
        </div>
      </fieldset>
    </form>
    <p v-else-if="schedule">从启动器打开独立的日服本丸，即可设置自动开工。</p>
    <p v-if="message" role="status">{{ message }}</p>
  </section>
</template>

<style scoped>
.jp-daily-schedule { margin: 16px 24px 0; padding: 18px 20px; border: 1px solid var(--paper-line); background: var(--paper-panel); }
fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
header, .row { display: flex; align-items: center; flex-wrap: wrap; gap: 12px 20px; }
.expedition, .footer { margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--paper-line); }
.footer p { margin: 0; flex: 1 1 300px; }
.slots { margin-top: 12px; gap: 10px; }
.slot { display: inline-flex; gap: 6px; align-items: center; }
header { justify-content: space-between; margin-bottom: 14px; }
h2 { margin: 0; font-size: 18px; }
label { display: inline-flex; align-items: center; gap: 8px; }
p { margin: 10px 0 0; color: var(--ink-dim); line-height: 1.55; }
@media (max-width: 600px) { .jp-daily-schedule { margin: 12px 12px 0; padding: 14px; } }
</style>
