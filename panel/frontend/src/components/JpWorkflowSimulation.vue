<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { WorkflowPreset } from '../types'
import { jpNodes, simulateStep } from '../jpWorkflow'

const props = defineProps<{ draft: WorkflowPreset; active: boolean }>()
const preview = ref(false)
const cursor = ref(-1)
const logs = ref<string[]>([])
let timer: number | undefined
const rows = computed(() => props.draft.nodes.map(node => {
  const def = jpNodes.find(item => item.type === node.type)
  const settings = def?.params.map(field => {
    const value = node.params[field.key]
    const option = field.options?.find(item => Array.isArray(item) && item[0] === value)
    const label = Array.isArray(option) ? option[1] : typeof value === 'boolean' ? (value ? '开' : '关') : '未知'
    return field.label + '：' + label
  })
  return { label: def?.label ?? node.type, detail: settings?.join(' · ') ?? '未接入' }
}))
function reset() {
  window.clearTimeout(timer)
  cursor.value = -1
  logs.value = []
  preview.value = false
}
// A preview is valid only for the exact draft currently displayed.
watch(() => [props.active, JSON.stringify(props.draft)], reset, { flush: 'sync' })
onBeforeUnmount(() => window.clearTimeout(timer))
function advance() {
  const index = cursor.value
  const result = simulateStep(props.draft.nodes[index])
  logs.value.push('第 ' + (index + 1) + ' 步 · ' + rows.value[index].label + ' · ' + result.message)
  if (!result.ok || index + 1 === rows.value.length) {
    cursor.value = -1
    return
  }
  cursor.value++
  timer = window.setTimeout(advance, 450)
}
function start() {
  if (!preview.value || !rows.value.length || cursor.value >= 0) return
  logs.value = []
  cursor.value = 0
  timer = window.setTimeout(advance, 450)
}
</script>
<template>
  <section class="wf-finish" aria-label="日服离线模拟">
    <p>流程保存在当前浏览器的日服空间。实跑未接入，模拟使用每块设置的结果。</p>
    <button v-if="!preview" class="wf-button" :disabled="!rows.length" @click="preview = true">预览执行顺序</button>
    <template v-else>
      <ol aria-label="执行预览"><li v-for="(row, i) in rows" :key="i" :aria-current="i === cursor ? 'step' : undefined">
        <strong>{{ row.label }}</strong> · {{ row.detail }}
        <b v-if="i === cursor"> ← 正在模拟</b>
      </li></ol>
      <button class="wf-button wf-primary" :disabled="cursor >= 0" @click="start">开始离线模拟</button>
      <ol role="log" aria-label="模拟日志"><li v-for="line in logs" :key="line">{{ line }}</li></ol>
    </template>
  </section>
</template>
