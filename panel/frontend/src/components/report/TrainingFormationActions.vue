<script setup lang="ts">
import { computed, ref } from 'vue'
import { api } from '../../api'
import { formationSlotForCandidate, presetCandidatePickable } from '../../formation'
import type { KyoukaSquadMember, KyoukaSquadPlan } from '../../types'

const props = defineProps<{ plan: KyoukaSquadPlan; formationVerified: boolean }>()
const dialog = ref<HTMLDialogElement>()
const action = ref<'save' | 'main' | 'support'>('save')
const rows = ref<Array<{ position: number; member: KyoukaSquadMember }>>([])
const selected = ref<number[]>([])
const saving = ref(false)
const notice = ref('')
const error = ref('')
const presetName = computed(() => `强化计划·${props.plan.difficulty}练级队`)
const captainChanges = computed(() => props.plan.support.flatMap(member =>
  member.team_no != null && !member.already_captain ? [{ position: member.team_no, member }] : []))
const title = computed(() => ({
  save: '保存第一部队预设', main: '套用到第一部队', support: '更换支援队长',
})[action.value])

function preview(next: typeof action.value) {
  action.value = next
  rows.value = next === 'support' ? captainChanges.value
    : props.plan.main.slice(0, 6).map((member, index) => ({ position: member.slot_no ?? index + 1, member }))
  selected.value = rows.value.map(row => row.position)
  notice.value = ''
  error.value = ''
  dialog.value?.showModal()
}

async function confirm() {
  if (!selected.value.length || saving.value) return
  saving.value = true
  error.value = ''
  const requested = rows.value.filter(row => selected.value.includes(row.position))
  let savedName = ''
  try {
    const { candidate_pool: pool } = await api.honmaruProfile()
    if (!pool?.done) throw new Error('刀帐还没有读齐，请同步刀帐后再试。')
    const byId = new Map(pool.entries.map(entry => [entry.observation_id, entry]))
    const slots = Object.fromEntries(requested.map(({ position, member }) => {
      const entry = member.observation_id ? byId.get(member.observation_id) : undefined
      if (!entry || !presetCandidatePickable(entry) || entry.name_zh !== member.name_zh ||
          entry.level !== member.level ||
          (['normal', 'kiwame'].includes(member.form) && entry.form_status !== member.form)) {
        throw new Error(`「${member.name_zh}」与最新刀帐对不上，请刷新规划后重新查看推荐。`)
      }
      return [position, formationSlotForCandidate(entry)]
    }))
    if (action.value === 'support') {
      await api.run('apply_training_captains', { captains: slots })
      notice.value = '已开始更换选中的支援队长。进度和结果可在「当前任务」查看。'
    } else {
      const draft = { name: presetName.value, target_team: 1, slots }
      const { formations } = await api.customFormations()
      const existing = formations.find(preset => preset.name === draft.name &&
        preset.target_team === 1 && JSON.stringify(preset.slots) === JSON.stringify(slots))
      const saved = existing ?? (await api.saveCustomFormation(draft)).formation
      savedName = saved.name
      if (action.value === 'main') {
        await api.run('apply_formation_preset', { preset_id: saved.id, confirmed_slots: slots })
      }
      notice.value = action.value === 'save' ? `已保存「${savedName}」，可在「刀剑 → 部队预设」查看。`
        : `已保存「${savedName}」并开始换人。进度和结果可在「当前任务」查看。`
    }
    dialog.value?.close()
  } catch (cause) {
    const message = cause instanceof Error ? cause.message : '操作没有完成，请重试。'
    error.value = savedName ? `已保存「${savedName}」。${message}` : message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="training-actions">
    <div class="training-buttons">
      <button v-if="plan.main.length" type="button" class="secondary" :disabled="saving" @click="preview('save')">存为部队预设</button>
      <button v-if="formationVerified && plan.main.length" type="button" class="secondary" :disabled="saving" @click="preview('main')">套用到第一部队</button>
      <button v-if="formationVerified && captainChanges.length" type="button" class="secondary" :disabled="saving" @click="preview('support')">更换支援队长</button>
    </div>
    <p v-if="notice" class="training-notice" role="status">{{ notice }}</p>
    <dialog ref="dialog" class="training-dialog" :aria-label="title" @cancel="saving && $event.preventDefault()">
      <h3>{{ title }}</h3>
      <p>{{ action === 'support' ? '勾选要调整的部队，只更换队长。' : '勾选要写入预设的位置，想留的位置可以取消勾选。' }}</p>
      <div class="training-rows">
        <label v-for="{ position, member } in rows" :key="position">
          <input v-model="selected" type="checkbox" :value="position" :disabled="saving">
          <span>{{ action === 'support' ? `部队${position}队长` : `${position} 号位` }}</span>
          <strong>{{ member.name_zh }} <small>{{ member.form_label }} · Lv.{{ member.level }}</small></strong>
        </label>
      </div>
      <p v-if="error" class="training-error" role="alert">{{ error }}</p>
      <div class="training-buttons dialog-buttons">
        <button type="button" class="secondary" :disabled="saving" @click="dialog?.close()">取消</button>
        <button type="button" class="primary" :disabled="saving || !selected.length" @click="confirm">
          {{ saving ? '处理中…' : action === 'save' ? '确认保存' : '确认换人' }}
        </button>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.training-actions { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--paper-line); }
.training-buttons { display: flex; flex-wrap: wrap; gap: 8px; }
.training-buttons button { padding: 6px 10px; }
.training-notice { color: var(--ink-dim); font-size: 12px; }
.training-dialog { width: min(450px, calc(100vw - 32px)); padding: clamp(14px, 4vw, 24px); box-sizing: border-box; border: 1px solid var(--paper-line); border-radius: 12px; background: var(--paper-card); color: var(--ink); }
.training-dialog::backdrop { background: rgb(0 0 0 / 38%); }
.training-dialog h3 { margin: 0 0 8px; }
.training-dialog p, .training-dialog small { color: var(--ink-dim); font-size: 12px; }
.training-rows { display: grid; gap: 5px; margin: 14px 0; }
.training-rows label { display: grid; grid-template-columns: auto auto minmax(0, 1fr); align-items: baseline; gap: 8px; padding: 8px; background: var(--paper); border: 1px solid var(--paper-line); border-radius: 6px; cursor: pointer; }
.training-rows strong { overflow-wrap: anywhere; }
.training-rows small { font-weight: normal; }
.training-dialog .training-error { color: var(--danger-ink, #9f3d28); }
.dialog-buttons { justify-content: flex-end; }
</style>
