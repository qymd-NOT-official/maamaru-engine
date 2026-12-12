<script setup lang="ts">
import { computed, ref } from 'vue'
import { conditions, freshCheck, review, stopReason, type Check } from './hakodateCheck'

const current = ref(freshCheck())
const before = ref<Check | null>(null)
const submitted = ref(false)
const home = ref('')
const xp = ref('')
const lost = ref('')
const report = computed(() => {
  if (!submitted.value) return ''
  if (!before.value) return stopReason(current.value)
  return review(before.value, { home: home.value, state: current.value, xp: xp.value, lost: lost.value })
})

function check() {
  submitted.value = true
  if (before.value || stopReason(current.value)) return
  before.value = current.value
  current.value = freshCheck()
  submitted.value = false
}

function clear() {
  before.value = null
  current.value = freshCheck()
  submitted.value = false
  home.value = xp.value = lost.value = ''
}
</script>

<template>
  <details class="hakodate">
    <summary>函馆 1-1 · 手动单圈核对</summary>
    <p>对照当前游戏画面填写。这里只给建议；离开执务台或刷新会清空本圈。</p>
    <p v-if="before" role="status">出门检查通过。建议手动用第 {{ before.team }} 队打一圈函馆。出门名单：{{ before.roster.trim().split('\n').join('、') }}。如出门前改队，请清空重查。</p>
    <form @submit.prevent="check" @input="submitted = false">
      <fieldset>
        <legend>{{ before ? '返城核对' : '出门检查' }}</legend>
        <label v-if="before">本圈结算已看清，已返回本丸
          <select v-model="home"><option value="">未确认</option><option value="yes">已确认</option><option value="no">未返回或结果不明</option></select>
        </label>
        <label>当前队号 <select v-model="current.team"><option value="">未确认</option><option v-for="n in 4" :key="n" :value="String(n)">{{ n }}</option></select></label>
        <label>当前完整名单，每行一振（练级刀写第一行，同名加标记）
          <textarea v-model="current.roster" rows="3"></textarea>
        </label>
        <label>练级刀当前等级 <input v-model="current.level" inputmode="numeric"></label>
        <label v-for="[key, label] in conditions" :key="key">{{ label }}
          <select v-model="current.answers[key]">
            <option :value="undefined">未确认</option><option value="yes">已确认</option><option value="no">不满足</option>
            <option v-if="key === 'injury'" value="heavy">有重伤</option>
          </select>
        </label>
        <template v-if="before">
          <label>结算显示的练级刀本圈所得经验 <input v-model="xp" inputmode="numeric"></label>
          <label>本圈损失刀装件数 <input v-model="lost" inputmode="numeric"></label>
        </template>
      </fieldset>
      <button type="submit" class="primary">{{ before ? '核对本圈' : '检查能否手动出门' }}</button>
      <button v-if="before" type="button" class="secondary" @click="clear">清空本圈</button>
      <p role="status" v-if="report">{{ report }}</p>
    </form>
  </details>
</template>

<style scoped>
.hakodate { padding: 1rem; border: 1px solid var(--paper-line); background: var(--paper-panel); }
summary { cursor: pointer; font-weight: 600; }
fieldset, label { display: grid; gap: .35rem; }
fieldset { margin: .75rem 0; gap: .7rem; }
input, select, textarea { max-width: 100%; }
</style>
