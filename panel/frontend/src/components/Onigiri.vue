<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps<{ mood: 'idle' | 'run' | 'think' | 'done' | 'error' | 'rest' }>()
const emit = defineEmits<{ pet: [] }>()
// onigiri.png 每帧 32 × 26，每行最多 40 帧。最后一项是减少动态效果时的静帧。
const clips = {
  idle: [0, 34, 0], run: [1, 32, 4], think: [2, 30, 10],
  done: [3, 24, 7], error: [4, 32, 14], rest: [5, 40, 22],
  hold: [6, 1, 4], bounce: [6, 13, 4],
} as const
const touch = ref<'hold' | 'bounce' | null>(null)
const pose = computed(() => touch.value ?? props.mood)
const style = computed(() => {
  const [row, count, still] = clips[pose.value]
  const start = pose.value === 'bounce' ? 5 : 0
  const column = (i: number) => 100 * i / 39 + '%'
  return {
    '--row': 100 * row / 6 + '%', '--still': column(still),
    '--start': column(start), '--end': column(start + count),
    '--duration': count / 12 + 's', '--frames': count,
  }
})
let timer: number | undefined
function hold(event: PointerEvent | KeyboardEvent) {
  if ('pointerId' in event) {
    if (!event.isPrimary || event.button !== 0) return
    const button = event.currentTarget as HTMLButtonElement
    button.setPointerCapture(event.pointerId)
  } else if (event.repeat) return
  window.clearTimeout(timer)
  touch.value = 'hold'
}
function activate(event: MouseEvent) {
  // 辅助技术可能直接发送 click，无按下和抬起事件。
  if (event.detail === 0 && !touch.value) {
    touch.value = 'hold'
    release()
  }
}
function release() {
  if (touch.value !== 'hold') return
  touch.value = 'bounce'
  emit('pet')
  timer = window.setTimeout(() => { touch.value = null }, clips.bounce[1] * 1000 / 12)
}
watch(() => props.mood, mood => {
  if (mood === 'error' || mood === 'done') touch.value = null
})
onBeforeUnmount(() => window.clearTimeout(timer))
</script>

<template>
  <button type="button" class="stage-rice" aria-label="摸摸饭团" title="按住摸摸，松开回弹"
          :data-pose="pose" @pointerdown="hold" @pointerup="release" @lostpointercapture="release"
          @pointercancel="release" @keydown.space.prevent="hold" @keydown.enter.prevent="hold"
          @keyup.space.prevent="release" @keyup.enter.prevent="release" @blur="release"
          @click="activate">
    <span :key="pose" :style="style" aria-hidden="true"></span>
  </button>
</template>

<style scoped>
.stage-rice {
  position: absolute; z-index: 1; right: 12%; bottom: -8px;
  width: 128px; aspect-ratio: 32 / 26; touch-action: none; user-select: none;
  filter: drop-shadow(0 2px 0 #392e2355) drop-shadow(0 0 1px #33291099);
}
.stage-rice span {
  display: block; width: 100%; height: 100%; image-rendering: pixelated;
  background: url('../assets/onigiri.png') var(--still) var(--row) / 4000% 700% no-repeat;
  pointer-events: none;
}
@media (prefers-reduced-motion: no-preference) {
  .stage-rice:not([data-pose="hold"]) span {
    animation: play var(--duration) steps(var(--frames)) infinite;
  }
  .stage-rice[data-pose="done"] span { background-position-x: 0%; }
  .stage-rice:is([data-pose="done"],[data-pose="bounce"]) span { animation-iteration-count: 1; }
}
@keyframes play {
  from { background-position-x: var(--start); }
  to { background-position-x: var(--end); }
}
@media (max-width: 1100px), (max-height: 810px) {
  .stage-rice { width: 96px; bottom: -6px; }
}
@media (max-width: 720px) {
  .stage-rice { width: 80px; right: 7%; bottom: -5px; }
}
</style>
