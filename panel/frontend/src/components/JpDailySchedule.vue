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
    message.value = '没能读取日服日课安排，请重新打开规划页。'
  }
})

async function save() {
  if (!schedule.value) return
  saving.value = true
  try {
    schedule.value = await api.saveJpDailySchedule(schedule.value.enabled, schedule.value.time)
    message.value = '日服日课安排已保存。'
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
      <h2 id="jp-daily-schedule-title">日服一键日课</h2>
      <button class="secondary" type="button" @click="emit('configure')">调整日课项目</button>
    </header>
    <form v-if="schedule?.available" @submit.prevent="save">
      <label class="jp-daily-enable"><input v-model="schedule.enabled" type="checkbox">每天到点开工</label>
      <label>开工时间 <input v-model="schedule.time" type="time" required></label>
      <button class="primary" type="submit" :disabled="saving">{{ saving ? '保存中…' : '保存安排' }}</button>
    </form>
    <p v-if="schedule?.available">按电脑时间执行已保存的日课项目。请保持启动器运行，到点会打开日服游戏。当天安排最多启动一次，忙时在半小时内补跑。</p>
    <p v-else-if="schedule">从启动器打开独立的日服本丸，即可设置自动开工。</p>
    <p v-if="schedule?.last_started_day">上次定时开工 {{ schedule.last_started_day }}</p>
    <p v-if="message" role="status">{{ message }}</p>
  </section>
</template>

<style scoped>
.jp-daily-schedule { margin: 16px 24px 0; padding: 18px 20px; border: 1px solid var(--paper-line); background: var(--paper-panel); }
header, form { display: flex; align-items: center; flex-wrap: wrap; gap: 12px 20px; }
header { justify-content: space-between; margin-bottom: 14px; }
h2 { margin: 0; font-size: 18px; }
label { display: inline-flex; align-items: center; gap: 8px; }
p { margin: 10px 0 0; color: var(--ink-dim); line-height: 1.55; }
@media (max-width: 600px) { .jp-daily-schedule { margin: 12px 12px 0; padding: 14px; } }
</style>
