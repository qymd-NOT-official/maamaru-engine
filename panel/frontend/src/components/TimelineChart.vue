<script setup lang="ts">
import { computed } from 'vue'
import { chartTicks, percent, tickText, type TimelineChartData } from './timelineChart'

const props = defineProps<{ chart: TimelineChartData }>()
const ticks = computed(() => chartTicks(props.chart.minutes))
const compactTicks = computed(() => chartTicks(props.chart.minutes, true))
function left(minute: number) { return percent(minute, props.chart.minutes) + '%' }
</script>

<template>
  <div class="tl-chart tl-wide">
    <slot name="drag" />
    <div class="tl-ticks">
      <span v-for="t in ticks" :key="t" class="tl-tick" :class="{ 'tl-tick-end': t === chart.minutes }" :style="{ left: left(t) }">{{ tickText(t, chart.minutes) }}</span>
    </div>
    <div class="tl-axis">
      <span v-for="t in ticks" :key="t" class="tl-gridline" :style="{ left: left(t) }"></span>
      <div v-for="m in chart.markers" :key="m.kind" class="tl-marker" :style="{ left: left(m.time_min) }"><i>{{ m.label }}</i></div>
      <div class="tl-now" :style="{ left: left(chart.now) }"></div>
      <slot>
        <div v-for="(label, index) in chart.labels" :key="label" class="tl-lane">
          <span class="tl-lane-tag">{{ label }}</span>
          <span v-for="b in chart.blocks.filter(item => item.lane === (index ? 'task' : 'expedition'))" :key="b.key"
            class="tl-point" :class="'is-' + b.lane" :style="{ left: b.left + '%' }" :title="b.title"></span>
        </div>
      </slot>
    </div>
  </div>
  <div class="tl-compact">
    <div class="tl-mini-meta">
      <span><i class="is-expedition"></i>{{ chart.labels[0] }} <i class="is-task"></i>{{ chart.labels[1] }}<template v-if="chart.blocks.some(b => b.lane === 'suggest')"> <i class="is-suggest"></i>建议</template></span>
      <span>{{ chart.note }}</span>
    </div>
    <div class="tl-mini-axis" aria-label="时间概览">
      <span v-for="t in compactTicks.slice(1, -1)" :key="t" class="tl-mini-grid" :style="{ left: left(t) }"></span>
      <span v-if="chart.minutes > 1440" class="tl-mini-reset" style="left:100%" :title="chart.note"></span>
      <span class="tl-mini-now" :style="{ left: left(chart.now) }" title="现在"></span>
      <span v-for="b in chart.blocks" :key="b.key" class="tl-mini-block" :class="['is-' + b.lane, b.cls]"
        :style="{ left: b.left + '%', width: b.width == null ? '5px' : b.width + '%' }" :title="b.title"></span>
    </div>
    <div class="tl-mini-ticks">
      <span v-for="t in compactTicks" :key="t">{{ tickText(t, chart.minutes, true) }}</span>
    </div>
    <div v-if="chart.rows.length" class="tl-agenda">
      <strong class="tl-agenda-title">{{ chart.heading }}</strong>
      <div v-for="row in chart.rows" :key="row.key" class="tl-agenda-row" :class="{ 'is-current': row.current }">
        <time>{{ row.time }}</time>
        <span class="tl-agenda-dot" :class="row.tone"></span>
        <span class="tl-agenda-copy"><b>{{ row.title }}</b><small>{{ row.detail }}</small></span>
      </div>
    </div>
    <p v-else-if="chart.heading" class="empty">今天还没有执行记录</p>
  </div>
</template>

<style scoped>
.tl-point { position: absolute; top: 50%; width: 9px; height: 16px; border-radius: 3px; background: #c8ae77; transform: translate(-50%, -50%); }
.tl-point.is-task { background: #7da17c; }
</style>
