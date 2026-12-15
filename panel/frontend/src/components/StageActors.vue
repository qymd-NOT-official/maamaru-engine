<script setup lang="ts">
// 近侍舞台：饭团 + 玩家选中的刀剑男士（透明像素立绘）。
// 待命期间两位会随机串门打招呼；任务跑完时追加一次收工寒暄。
// 串门复用 CSS 动画；点击果冻用 Web Animations，主题换皮不影响状态机。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import Onigiri from './Onigiri.vue'
import { companion } from '../companion'

const isHasebe = computed(() => companion.value === 'hasebe')
const props = defineProps<{ mood: 'idle' | 'run' | 'think' | 'done' | 'error' }>()
const resting = ref(false)
const mood = computed(() => props.mood === 'idle' && resting.value ? 'rest' : props.mood)

type Phase = 'idle' | 'approach' | 'chat' | 'leave'
type ChatLine = { who: 'rice' | 'kogi'; text: string }

const phase = ref<Phase>('idle')
const riceLine = ref('')
const kogiLine = ref('')
const clickLines = {
  rice: ['米饭压实啦！', '海苔贴得好好的！', '要一起喝茶吗？'],
  kogi: ['哦呀，叫我吗？', '毛发可要轻些摸。', '来杯茶，再配些油豆腐吧。'],
}
const bounces = new Map<HTMLElement, Animation>()

function poke(who: 'rice' | 'kogi', event?: MouseEvent) {
  const actor = event?.currentTarget as HTMLElement | undefined
  if (actor && !reducedMotion.matches) {
    bounces.get(actor)?.cancel()
    const squash = 0.84
    const bounce = actor.animate([
      { scale: '1 1', offset: 0 },
      { scale: `1.18 ${squash}`, offset: 0.18 },
      { scale: '0.88 1.16', offset: 0.43 },
      { scale: '1.06 0.94', offset: 0.66 },
      { scale: '0.98 1.03', offset: 0.84 },
      { scale: '1 1', offset: 1 },
    ], { duration: 560, easing: 'ease-in-out' })
    bounces.set(actor, bounce)
    bounce.onfinish = () => { if (bounces.get(actor) === bounce) bounces.delete(actor) }
  }
  if (props.mood !== 'idle') return
  cancelInteraction()
  riceLine.value = who === 'rice' ? pick(clickLines.rice) : ''
  kogiLine.value = who === 'kogi' ? pick(isHasebe.value ? ['主，有什么吩咐？', '我在这里，随时听候差遣。', '休息片刻也无妨，我会陪着您。'] : clickLines.kogi) : ''
  later(() => {
    phase.value = 'idle'
    riceLine.value = ''
    kogiLine.value = ''
    scheduleNext()
  }, 4000)
}

const idleChats: ChatLine[][] = [
  [
    { who: 'rice', text: '小狐丸大人——！' },
    { who: 'kogi', text: '哦呀，小饭团。' },
    { who: 'rice', text: '今天的本丸也很和平呢！' },
  ],
  [
    { who: 'kogi', text: '今天的海苔很精神嘛。' },
    { who: 'rice', text: '嘿嘿，被夸了！' },
  ],
  [
    { who: 'rice', text: '要一起喝茶吗？' },
    { who: 'kogi', text: '好啊，配油豆腐就更好了。' },
  ],
]
const finishChats: ChatLine[][] = [
  [
    { who: 'rice', text: '任务完成啦！' },
    { who: 'kogi', text: '辛苦了，来杯茶吧。' },
  ],
  [
    { who: 'kogi', text: '做得漂亮。' },
    { who: 'rice', text: '都是主人的功劳！' },
  ],
]

const hasebeIdleChats: ChatLine[][] = [
  [{ who: 'rice', text: '长谷部大人，喝杯茶吧！' }, { who: 'kogi', text: '多谢。也给主留一杯。' }],
  [{ who: 'kogi', text: '饭团，今日也辛苦了。' }, { who: 'rice', text: '嘿嘿，一起陪着主人吧！' }],
]
const hasebeFinishChats: ChatLine[][] = [
  [{ who: 'rice', text: '这趟忙完啦！' }, { who: 'kogi', text: '辛苦了，请主歇息片刻。' }],
]

const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
let timers: number[] = []
let disposed = false

function later(fn: () => void, ms: number) {
  timers.push(window.setTimeout(() => { if (!disposed) fn() }, ms))
}
function clearTimers() {
  timers.forEach(id => window.clearTimeout(id))
  timers = []
}
function pick<T>(list: T[]): T {
  return list[Math.floor(Math.random() * list.length)]
}

function scheduleNext() {
  if (props.mood !== 'idle' || reducedMotion.matches) return
  later(() => { resting.value = true }, 30000)
  later(() => startInteraction(pick(isHasebe.value ? hasebeIdleChats : idleChats)), 45000 + Math.random() * 45000)
}

function startInteraction(lines: ChatLine[]) {
  if (props.mood !== 'idle' || reducedMotion.matches || phase.value !== 'idle') return
  resting.value = false
  phase.value = 'approach'
  later(() => {
    phase.value = 'chat'
    let t = 0
    for (const line of lines) {
      later(() => {
        if (line.who === 'rice') riceLine.value = line.text
        else kogiLine.value = line.text
      }, t)
      t += 2300
    }
    later(() => {
      phase.value = 'leave'
      riceLine.value = ''
      kogiLine.value = ''
    }, t + 400)
    later(() => {
      phase.value = 'idle'
      scheduleNext()
    }, t + 1800)
  }, 1500)
}

function cancelInteraction() {
  resting.value = false
  clearTimers()
  phase.value = 'idle'
  riceLine.value = ''
  kogiLine.value = ''
}

watch(() => props.mood, (now, before) => {
  cancelInteraction()
  if (now !== 'idle') return
  if (before === 'done') {
    startInteraction(pick(isHasebe.value ? hasebeFinishChats : finishChats))
  } else {
    scheduleNext()
  }
})

watch(companion, () => {
  cancelInteraction()
  bounces.forEach(animation => animation.cancel())
  bounces.clear()
  scheduleNext()
})

onMounted(scheduleNext)
onBeforeUnmount(() => { disposed = true; clearTimers(); bounces.forEach(animation => animation.cancel()) })
</script>

<template>
  <div class="stage-actors" :class="`phase-${phase}`">
    <button type="button" class="stage-kogi" :aria-label="isHasebe ? '和压切长谷部打招呼' : '和小狐丸打招呼'" :style="isHasebe ? { backgroundImage: `url('/static/img/hasebe_frames/v1/idle.png')` } : undefined" @click="poke('kogi', $event)"></button>
    <Onigiri :mood="mood" @pet="poke('rice')" />
    <div v-if="kogiLine" class="stage-bubble bubble-kogi" role="status">{{ kogiLine }}</div>
    <div v-if="riceLine" class="stage-bubble bubble-rice" role="status">{{ riceLine }}</div>
  </div>
</template>
