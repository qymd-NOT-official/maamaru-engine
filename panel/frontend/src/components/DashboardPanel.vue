<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api'
import PanelHeader from './PanelHeader.vue'
import PaperCard from './PaperCard.vue'
import { runTitle } from './report/reportModel'

const emit = defineEmits<{ openReport: [] }>()

const data = ref<any>(null)
const activityEvents = ref<any[]>([])
const recentRuns = ref<any[]>([])
const error = ref('')
const now = ref(Date.now())
let timer = 0

const resources = computed(() => data.value?.inventory?.resources || null)
const primaryResources = ['小判', '甲州金', '委托符', '加速符']
const basicResources = ['木炭', '玉钢', '冷却材', '砥石']
const resourceIcons: Record<string, string> = {
  小判: 'koban.png', 甲州金: 'koushu-gold.png', 委托符: 'request-token.png', 加速符: 'speed-token.png',
}

function resourceValue(name: string) {
  const value = resources.value?.[name]
  return value == null ? '未读到' : Number(value).toLocaleString()
}

function duration(seconds: number) {
  const value = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(value / 3600)
  const minutes = Math.floor((value % 3600) / 60)
  const secs = value % 60
  if (hours) return `${hours}小时${String(minutes).padStart(2, '0')}分`
  if (minutes) return `${minutes}分${String(secs).padStart(2, '0')}秒`
  return `${secs}秒`
}

function remaining(item: any) {
  if (item.remain_sec == null) return '时间不明'
  const loadedAt = data.value?._loadedAt || now.value
  const left = Math.max(0, Number(item.remain_sec) - (now.value - loadedAt) / 1000)
  return left ? `剩 ${duration(left)}` : '🎉 已经回来啦，等你接它'
}

function furnaceLabel(furnace: any) {
  if (furnace.state !== '锻造中') return `炉${furnace.slot} ${furnace.state}`
  if (furnace.remain_sec != null && Number(furnace.remain_sec) <= 0) return `炉${furnace.slot} 应该完成了`
  if (furnace.remain_sec == null) return `炉${furnace.slot} 锻造中 时间未识别`
  return `炉${furnace.slot} 锻造中 ${duration(Number(furnace.remain_sec))}`
}

function furnaceBusy(furnace: any) {
  return furnace.state === '锻造中' && (furnace.remain_sec == null || Number(furnace.remain_sec) > 0)
}

async function load() {
  try {
    data.value = { ...(await api.dashboard()), _loadedAt: Date.now() }
    error.value = ''
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取失败'
  }
  try {
    const [recent, runPage] = await Promise.all([api.dataEvents(200), api.dataRuns(5)])
    const since = Date.now() / 1000 - 86400
    activityEvents.value = recent.items.filter(item => item.ts >= since)
    recentRuns.value = runPage.items
  } catch (_) {
    activityEvents.value = []
    recentRuns.value = []
  }
}

function endedRecently(run: any) {
  return Number(run?.ended_at || 0) >= Date.now() / 1000 - 86400
}

function reportBelongsToRun(report: any, run: any) {
  if (!report?.finished || run?.script !== 'daily') return false
  if (report.run_id) return report.run_id === run.run_id
  // 兼容升级前没有 run_id 的成绩单：只认落在本轮起止时间内的那一份。
  const finishedAt = Date.parse(String(report.finished_at || '').replace(' ', 'T') + '+08:00') / 1000
  return Number.isFinite(finishedAt)
    && finishedAt >= Number(run.started_at || 0) - 5
    && finishedAt <= Number(run.ended_at || 0) + 5
}

const caretakerBrief = computed(() => {
  const running = data.value?.running
  if (running?.active) return {
    tone: 'working', title: running.flavor || `${running.label || '狐之助'}正在忙`,
    detail: running.step ? `目前做到：${String(running.step).replace(/^.*?:/, '')}` : '正在准备下一步，不需要你操作。',
  }

  const latest = recentRuns.value.find(endedRecently)
  if (latest?.status === 'failed') return {
    tone: 'alert', title: `${runTitle(latest)}没有顺利收工`,
    detail: '这轮已经停止操作，具体停在哪里可以去账房的记录查看。',
  }
  if (latest?.status === 'stopped') return {
    tone: 'calm', title: '这轮已按你的要求停止',
    detail: `${runTitle(latest)}没有继续操作游戏，本丸现在是安全的。`,
  }

  const dailyReport = reportBelongsToRun(data.value?.latest_report, latest)
    ? data.value.latest_report : null
  const steps: Array<{ name: string; status: string }> = dailyReport?.steps || []
  if (dailyReport && !dailyReport.all_green) {
    const failed = steps.filter(step => !/^[✓⏭]/u.test(step.status.trimStart()))
      .map(step => step.name)
    return {
      tone: 'alert', title: '刚才日课有翻车项',
      detail: failed.length ? `需要看一眼：${failed.join('、')}。` : '成绩单没有全绿，具体记录可以去账房查看。',
    }
  }

  if (latest) {
    let detail = `${runTitle(latest)}已经完成。`
    if (latest.script === 'edocastle') {
      const keys = activityEvents.value.filter(item => item.run_id === latest.run_id
        && item.event_type === 'edocastle.run_completed')
        .reduce((sum, item) => sum + Number(item.payload?.keys || 0), 0)
      if (keys) detail = `${runTitle(latest)}，带回 ${keys.toLocaleString()} 把钥匙。`
    } else if (dailyReport?.all_green) {
      const skipped = steps.filter(step => step.status.trimStart().startsWith('⏭'))
      detail = skipped.length
        ? `一键日课已收工，已跳过：${skipped.map(step => step.name).join('、')}。`
        : `一键日课已经全部跑完，${steps.length} 项全绿。`
    }
    return { tone: 'calm', title: '本丸无事，刚刚顺利收工', detail }
  }

  return { tone: 'calm', title: '本丸无事', detail: '暂时没有需要你处理的事情，放心让狐之助待命。' }
})

onMounted(() => {
  load()
  timer = window.setInterval(() => { now.value = Date.now() }, 1000)
})
onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <section class="dashboard-panel">
    <PanelHeader title="本丸快照" :subtitle="data?.server_time ? `更新于 ${data.server_time.slice(11)}` : error" title-class="dashboard-title">
      <template #actions><button class="secondary dashboard-refresh" type="button" aria-label="刷新本丸快照" title="刷新" @click="load"></button></template>
    </PanelHeader>
    <div class="dashboard-grid">
      <PaperCard variant="dashboard" class="activity-card">
        <header class="caretaker-head"><h3>🦊 管家小报</h3><small>只说要紧的</small></header>
        <div class="caretaker-brief" :class="caretakerBrief.tone">
          <strong>{{ caretakerBrief.title }}</strong>
          <p>{{ caretakerBrief.detail }}</p>
        </div>
        <button class="report-link" type="button" @click="emit('openReport')">查看账房记录 →</button>
      </PaperCard>
      <PaperCard variant="dashboard" class="resources-card">
        <h3>💰 家底 <small>{{ data?.inventory?.captured_at ? `快照 ${data.inventory.captured_at.slice(5, 16)}` : '' }}</small></h3>
        <template v-if="resources">
          <div class="resource-grid">
            <div v-for="name in primaryResources" :key="name" class="resource">
              <img class="resource-icon" :src="`/static/img/ui/${resourceIcons[name]}`" alt="">
              <strong>{{ resourceValue(name) }}</strong><span>{{ name }}</span>
            </div>
          </div>
          <p class="resource-line"><span v-for="name in basicResources" :key="name">{{ name }} {{ resourceValue(name) }}</span></p>
          <p v-if="data.inventory.doko">刀位 {{ data.inventory.doko }}</p>
          <div class="chips furnaces"><span v-for="furnace in data.inventory.furnaces || []" :key="furnace.slot" :class="{ busy: furnaceBusy(furnace), done: !furnaceBusy(furnace) }">{{ furnaceLabel(furnace) }}</span></div>
        </template>
        <p v-else class="empty">还没有库存快照</p>
      </PaperCard>
      <PaperCard variant="dashboard">
        <h3>🏕 远征</h3>
        <div v-for="item in data?.expeditions || []" :key="item.team_no" class="exp-row">
          <b>部队{{ item.team_no }}</b><span>{{ item.map_code }} {{ item.map_name }}</span><em>{{ remaining(item) }}</em>
        </div>
        <p v-if="!data?.expeditions?.length" class="empty">没有部队在外面跑</p>
      </PaperCard>
      <PaperCard variant="dashboard">
        <h3>📋 日课</h3>
        <div v-if="data?.latest_report?.steps?.length" class="step-list">
          <span v-for="step in data.latest_report.steps" :key="step.name" :class="{ bad: !String(step.status).startsWith('✓') }">{{ step.name }}</span>
        </div>
        <p v-else class="empty">今天还没跑过日课</p>
      </PaperCard>
      <PaperCard variant="dashboard">
        <h3>🌱 内番</h3>
        <p v-if="data?.naihanka?.started_at">🌱 {{ data.naihanka.started_at }} 开始</p>
        <p v-else class="empty">内番闲着呢</p>
      </PaperCard>
    </div>
  </section>
</template>
