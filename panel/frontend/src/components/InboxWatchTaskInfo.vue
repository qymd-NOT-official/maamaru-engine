<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '../api'
import type { InboxWatchStatus } from '../types'
import AdvancedSettingLink from './AdvancedSettingLink.vue'

const props = defineProps<{ running: boolean }>()
const emit = defineEmits<{ configure: [] }>()
const status = ref<InboxWatchStatus | null>(null)
const unavailable = ref(false)
const reminderChannels = computed(() => {
  const settings = status.value?.settings
  const channels = [settings?.qq ? 'QQ' : '', settings?.ntfy ? 'ntfy' : ''].filter(Boolean)
  return channels.length ? channels.join('、') : '仅记日志'
})

watch(() => props.running, async running => {
  if (running) return
  try {
    status.value = await api.inboxWatch()
    unavailable.value = false
  } catch {
    unavailable.value = true
  }
}, { immediate: true })
</script>

<template>
  <div class="inbox-task-info">
    <p>查看游戏收件箱里待领邮件的到期时间。检查时只翻看，邮件仍由你领取。</p>
    <dl v-if="status && !unavailable">
      <div>
        <dt>定时检查</dt>
        <dd>{{ status.settings.enabled ? `每天 ${status.settings.time}` : '关闭' }}</dd>
      </div>
      <div>
        <dt>已选提醒渠道</dt>
        <dd>{{ reminderChannels }}</dd>
      </div>
      <div>
        <dt>上次检查</dt>
        <dd v-if="status.scanned_at != null">
          {{ new Date(status.scanned_at * 1000).toLocaleString('zh-CN') }}
          <span v-if="status.pending_count != null"> · {{ status.pending_count }} 封待领</span>
        </dd>
        <dd v-else>暂无记录</dd>
      </div>
    </dl>
    <p v-else-if="unavailable">暂时读不到检查记录，仍可手动检查。</p>
    <AdvancedSettingLink title="定时检查与临期提醒" summary="修改检查时间及 QQ、ntfy 提醒渠道" @open="emit('configure')" />
  </div>
</template>

<style scoped>
.inbox-task-info { display: grid; gap: 14px; padding-block: 18px; }
.inbox-task-info p { font-size: 14px; line-height: 1.6; }
.inbox-task-info dl { display: flex; flex-wrap: wrap; gap: 8px 28px; margin: 0; }
.inbox-task-info dl > div { display: grid; gap: 4px; }
.inbox-task-info dt { color: var(--ink-dim); font-size: 12px; }
.inbox-task-info dd { margin: 0; color: var(--ink); font-size: 14px; }
</style>
