<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '../../api'
import type { EventBriefingResponse, EventGuideEntry } from '../../types'
import PanelHeader from '../PanelHeader.vue'
import {
  BATTLE_OPTIONS,
  BONUS_VERDICT_META,
  DAMAGE_OPTIONS,
  GUIDE_CAVEAT_LABEL,
  PRESET_TEAM_OPTIONS,
  autofillFromGuide,
  briefingRequestBody,
  canSaveFormation,
  defaultBriefingForm,
  fatigueLabel,
  formLabel,
  formationSaveBody,
  guideEntryCaveat,
  loadBriefingForm,
  saveBriefingForm,
  splitGuideEntries,
  type EventBriefingFormData,
} from './eventBriefingModel'

const form = ref<EventBriefingFormData>(defaultBriefingForm())
const pick = ref('')
const swordOptions = ref<Array<{ name: string; type: string }>>([])
const swordOptionsFailed = ref(false)
const generating = ref(false)
const error = ref('')
const briefing = ref<EventBriefingResponse | null>(null)

// 攻略库：表单顶部的「选活动/地图」下拉数据源。加载失败不挡表单——手动填照旧能用。
const guideEntries = ref<EventGuideEntry[]>([])
const guideFailed = ref(false)
const guidePick = ref('')
const settingsOpen = ref(false)

const guideGroups = computed(() => splitGuideEntries(guideEntries.value))
const selectedGuideEntry = computed(() =>
  guideEntries.value.find(entry => entry.id === guidePick.value) ?? null)
// 数据存疑的条目（confidence medium/low）：回填字段旁挂「（待考）」，别把存疑数据当圣旨
const guideCaveat = computed(() => guideEntryCaveat(selectedGuideEntry.value))

onMounted(async () => {
  // 表单记忆只走 localStorage，不进后端 saved-settings 白名单
  form.value = loadBriefingForm()
  try {
    const data = await api.swords()
    swordOptions.value = (data.swords || [])
      .map(sword => ({ name: sword.name_zh || sword.name, type: sword.type }))
      .sort((a, b) => a.name.localeCompare(b.name, 'zh-Hans-CN'))
  } catch {
    swordOptionsFailed.value = true
  }
  try {
    const guide = await api.eventBriefingGuide()
    guideEntries.value = guide.entries || []
  } catch {
    guideFailed.value = true
  }
})

watch(form, value => saveBriefingForm(value), { deep: true })

function applyGuide() {
  const entry = selectedGuideEntry.value
  briefing.value = null
  settingsOpen.value = !entry
  if (!entry) return
  // 一次性回填：之后手动怎么改都不会被顶掉，再选别的条目才重填
  form.value = autofillFromGuide(form.value, entry)
}

const availableSwordOptions = computed(() =>
  swordOptions.value.filter(option => !form.value.bonusSwords.includes(option.name)))

function addBonusSword() {
  const name = pick.value
  if (!name || form.value.bonusSwords.includes(name)) return
  form.value.bonusSwords = [...form.value.bonusSwords, name]
  pick.value = ''
}

async function generate() {
  error.value = ''
  if (!form.value.name.trim()) {
    settingsOpen.value = true
    error.value = '活动得有个名字，参谋才知道给谁出主意。'
    return
  }
  generating.value = true
  try {
    briefing.value = await api.eventBriefing(
      briefingRequestBody(form.value), form.value.enemyFastSpear)
  } catch (cause) {
    briefing.value = null
    error.value = cause instanceof Error ? cause.message : '简报没生成出来，请重试'
  } finally {
    generating.value = false
  }
}

// ---- 编队候选一键落地：存成部队预设，可顺手直接套进游戏 ----
const presetTeam = ref(1)
const formationSaving = ref(false)
const formationNotice = ref('')
const formationNoticeFailed = ref(false)
const presetTeamLabel = computed(() =>
  PRESET_TEAM_OPTIONS.find(option => option.value === presetTeam.value)?.label ?? `部队${presetTeam.value}`)

async function saveFormation(apply: boolean) {
  if (!briefing.value || formationSaving.value) return
  formationSaving.value = true
  formationNotice.value = ''
  formationNoticeFailed.value = false
  try {
    const saved = await api.saveBriefingFormation(
      formationSaveBody(briefing.value, briefing.value.event.name, presetTeam.value))
    const presetName = saved.formation.name
    const stored = `${saved.overwritten ? '已覆盖同名预设' : '已存好'}「${presetName}」（覆盖${presetTeamLabel.value}）`
    if (!apply) {
      formationNotice.value = `${stored}。`
      return
    }
    await api.run('apply_formation_preset', { preset_id: saved.formation.id })
    formationNotice.value = `${stored}，已开工往游戏里套。过程和结果看左侧「当前任务」日志，套不完会如实喊停。`
  } catch (cause) {
    formationNoticeFailed.value = true
    formationNotice.value = cause instanceof Error ? cause.message : '操作没完成，请重试'
  } finally {
    formationSaving.value = false
  }
}
</script>

<template>
  <section class="briefing-panel">
    <PanelHeader variant="section" title="活动开幕参谋" />

    <form class="briefing-form" @submit.prevent="generate">
      <div class="briefing-setup">
        <label class="guide-pick">活动或地图
          <select v-model="guidePick" :disabled="guideFailed || !guideEntries.length" @change="applyGuide">
            <option value="">{{ guideFailed ? '攻略库没加载出来，手动填照旧能用' : '手动填写，或挑一份攻略……' }}</option>
            <optgroup label="轮替活动">
              <option v-for="entry in guideGroups.events" :key="entry.id" :value="entry.id">{{ entry.name }}</option>
            </optgroup>
            <optgroup label="常驻合战场">
              <option v-for="entry in guideGroups.maps" :key="entry.id" :value="entry.id">{{ entry.name }}</option>
            </optgroup>
          </select>
        </label>
        <button type="submit" class="primary" :disabled="generating">{{ generating ? '正在翻刀帐…' : '生成编队建议' }}</button>
      </div>
      <p v-if="guideCaveat" class="guide-caveat-line">这条攻略的部分数据还在考证中，回填后请对着游戏公告再核一眼。</p>

      <details class="briefing-settings" :open="settingsOpen" @toggle="settingsOpen = ($event.target as HTMLDetailsElement).open">
        <summary>调整条件</summary>
        <div class="briefing-fields">
          <label>活动名
            <input v-model="form.name" maxlength="40" placeholder="比如：战力扩充计划">
            <small v-if="guideCaveat" class="guide-caveat">{{ GUIDE_CAVEAT_LABEL }}</small>
          </label>
          <label>伤害类型
            <select v-model="form.damage">
              <option v-for="option in DAMAGE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
            <small v-if="guideCaveat" class="guide-caveat">{{ GUIDE_CAVEAT_LABEL }}</small>
          </label>
          <label>战场类型
            <select v-model="form.battle">
              <option v-for="option in BATTLE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
            <small v-if="guideCaveat" class="guide-caveat">{{ GUIDE_CAVEAT_LABEL }}</small>
          </label>
          <label>地图点数
            <input v-model="form.mapPoints" inputmode="numeric" placeholder="不知道就空着（1~99）">
            <small v-if="guideCaveat" class="guide-caveat">{{ GUIDE_CAVEAT_LABEL }}</small>
          </label>
          <label>建议等级
            <input v-model="form.recommendedLevel" inputmode="numeric" placeholder="不知道就空着（1~99）">
            <small v-if="guideCaveat" class="guide-caveat">{{ GUIDE_CAVEAT_LABEL }}</small>
          </label>
          <label class="briefing-spear">
            <input v-model="form.enemyFastSpear" type="checkbox">
            <span>敌方有高速枪（短刀优先铳兵）</span>
            <small v-if="guideCaveat" class="guide-caveat">{{ GUIDE_CAVEAT_LABEL }}</small>
          </label>
        </div>

        <div class="briefing-bonus">
          <label>加成刀（多选，名单来自刀剑图鉴）
            <select v-model="pick" :disabled="!availableSwordOptions.length" @change="addBonusSword">
              <option value="" disabled>{{ swordOptionsFailed ? '刀名清单没加载出来，刷新页签再试' : '选一把加进来' }}</option>
              <option v-for="option in availableSwordOptions" :key="option.name" :value="option.name">{{ option.name }}（{{ option.type }}）</option>
            </select>
          </label>
          <p v-if="selectedGuideEntry?.bonus_rule" class="briefing-bonus-hint">加成提示：{{ selectedGuideEntry.bonus_rule }}</p>
          <div v-if="form.bonusSwords.length" class="briefing-chips">
            <button
              v-for="name in form.bonusSwords"
              :key="name"
              type="button"
              class="briefing-chip"
              :title="`把 ${name} 从加成刀拿掉`"
              @click="form.bonusSwords = form.bonusSwords.filter(item => item !== name)"
            >{{ name }} ×</button>
          </div>
          <p v-else class="briefing-bonus-empty">没填加成刀也行，编队按战场类型走。</p>
        </div>

      </details>
    </form>

    <details v-if="selectedGuideEntry?.tips.length" class="guide-tips">
      <summary>
        攻略要点 · {{ selectedGuideEntry.name }}
        <small v-if="guideCaveat" class="guide-caveat">{{ GUIDE_CAVEAT_LABEL }}</small>
      </summary>
      <ul>
        <li v-for="tip in selectedGuideEntry.tips" :key="tip">{{ tip }}</li>
      </ul>
    </details>

    <p v-if="error" class="briefing-error" role="alert">{{ error }}</p>

    <div v-if="briefing" class="briefing-result">
      <p class="briefing-summary">{{ briefing.summary }}</p>

      <details v-if="briefing.warnings.length" class="briefing-warnings" aria-label="伤势与疲劳警示">
        <summary>伤势与疲劳提醒（{{ briefing.warnings.length }}）</summary>
        <ul>
          <li v-for="warning in briefing.warnings" :key="warning">{{ warning }}</li>
        </ul>
      </details>

      <section v-if="briefing.bonus.length" class="briefing-card" aria-label="加成刀评级">
        <h4>加成刀评级</h4>
        <ul class="briefing-bonus-list">
          <li v-for="item in briefing.bonus" :key="item.name" :class="['briefing-verdict', BONUS_VERDICT_META[item.verdict].tone]">
            <header>
              <strong>{{ item.name }}</strong>
              <em>{{ BONUS_VERDICT_META[item.verdict].label }}</em>
              <small v-if="item.level != null">{{ item.level }} 级<template v-if="item.form === 'kiwame'"> · 极</template></small>
            </header>
            <p>{{ item.reason }}</p>
          </li>
        </ul>
      </section>

      <section class="briefing-card" aria-label="编队候选">
        <h4>编队候选 <small>{{ briefing.formation.template_note }}</small></h4>
        <p class="briefing-wanted">优先刀种：{{ briefing.formation.wanted_types.join('、') }}</p>
        <ol v-if="briefing.formation.candidates.length" class="briefing-candidates">
          <li v-for="(candidate, index) in briefing.formation.candidates" :key="`${candidate.name}-${candidate.level}-${index}`">
            <strong>{{ candidate.name }}</strong>
            <span class="briefing-tags">
              <i>{{ candidate.type }}</i>
              <i>{{ candidate.level }} 级</i>
              <i>{{ formLabel(candidate.form) }}</i>
              <i :class="{ tired: candidate.fatigue != null && candidate.fatigue < 20 }">{{ fatigueLabel(candidate.fatigue) }}</i>
              <i v-if="candidate.injury" class="injured">{{ candidate.injury }}</i>
            </span>
          </li>
        </ol>
        <p v-else class="briefing-empty">刀帐里没挑出能上的刀——先去提升练度，或回「刀剑」页跑一次盘点。</p>
        <div v-if="canSaveFormation(briefing)" class="briefing-formation-actions">
          <label>目标部队
            <select v-model.number="presetTeam" :disabled="formationSaving">
              <option v-for="option in PRESET_TEAM_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
          </label>
          <button type="button" :disabled="formationSaving" @click="saveFormation(false)">存为部队预设</button>
          <button type="button" class="primary" :disabled="formationSaving" @click="saveFormation(true)">
            {{ formationSaving ? '参谋跑腿中……' : `存预设并套进${presetTeamLabel}` }}
          </button>
        </div>
        <p v-if="formationNotice" class="briefing-formation-notice" :class="{ failed: formationNoticeFailed }" role="status">{{ formationNotice }}</p>
        <p v-if="briefing.formation.train_note" class="briefing-train">{{ briefing.formation.train_note }}</p>
      </section>

      <section v-if="briefing.troops.length" class="briefing-card" aria-label="刀装决策">
        <h4>刀装决策</h4>
        <table class="briefing-troops">
          <thead><tr><th>刀</th><th>刀种</th><th>刀装</th><th>为什么</th></tr></thead>
          <tbody>
            <tr v-for="advice in briefing.troops" :key="advice.name + advice.troop">
              <td>{{ advice.name }}</td>
              <td>{{ advice.type }}</td>
              <td><strong>{{ advice.troop }}</strong></td>
              <td>{{ advice.why }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section v-if="briefing.flower.length" class="briefing-card" aria-label="控花提示">
        <h4>控花提示</h4>
        <ul class="briefing-flower">
          <li v-for="tip in briefing.flower" :key="tip">{{ tip }}</li>
        </ul>
      </section>
    </div>
  </section>
</template>

<style scoped>
.briefing-panel { display: grid; gap: 10px; }
.guide-pick { display: grid; gap: 5px; color: var(--ink-dim); font-size: 12px; }
.guide-pick select { width: 100%; }
.guide-caveat { color: var(--fox-gold-deep); font-size: 11px; font-weight: 400; }
.guide-caveat-line { margin: 0; padding: 6px 10px; color: var(--fox-gold-deep); background: color-mix(in srgb, #f4e8cf 75%, var(--paper-card)); border: 1px solid #d9bd84; border-radius: 8px; font-size: 12px; }
.guide-tips { padding: 10px 14px; background: color-mix(in srgb, #eef3e6 60%, var(--paper-card)); border: 1px solid var(--paper-line); border-radius: 10px; }
.guide-tips summary { color: var(--ink-dim); font-size: 13px; font-weight: 700; cursor: pointer; }
.guide-tips summary small { margin-left: 6px; }
.guide-tips ul { margin: 8px 0 0; padding-left: 18px; display: grid; gap: 5px; color: var(--ink-dim); font-size: 13px; }
.briefing-bonus-hint { margin: 6px 0 0; padding: 6px 10px; color: var(--fox-gold-deep); background: color-mix(in srgb, #f4e8cf 75%, var(--paper-card)); border: 1px solid #d9bd84; border-radius: 8px; font-size: 12px; }
.briefing-form { display: grid; gap: 12px; padding: 16px 18px; background: var(--paper-card); border: 1px solid var(--paper-line); border-radius: 12px; }
.briefing-setup { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: end; gap: 10px; }
.briefing-settings { border-top: 1px solid var(--paper-line); padding-top: 10px; }
.briefing-settings summary, .briefing-warnings summary { cursor: pointer; font-weight: 700; font-size: 13px; }
.briefing-settings[open] summary { margin-bottom: 12px; }
.briefing-settings .briefing-bonus { margin-top: 12px; }
.briefing-fields { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.briefing-form label { display: grid; gap: 5px; color: var(--ink-dim); font-size: 12px; }
.briefing-form input, .briefing-form select { width: 100%; min-width: 0; }
.briefing-spear { display: flex !important; align-items: center; gap: 8px !important; align-self: end; padding-bottom: 6px; }
.briefing-spear input { width: auto; }
.briefing-spear span { color: var(--ink); font-size: 13px; }
.briefing-bonus label { display: grid; gap: 5px; color: var(--ink-dim); font-size: 12px; }
.briefing-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.briefing-chip { padding: 3px 10px; color: var(--fox-gold-deep); background: color-mix(in srgb, #f4e8cf 75%, var(--paper-card)); border: 1px solid #d9bd84; border-radius: 999px; font-size: 12px; cursor: pointer; }
.briefing-bonus-empty { margin: 8px 0 0; color: var(--ink-dim); font-size: 12px; }
.briefing-error { margin: 0; padding: 10px 12px; color: #9f3d28; background: #f9e6df; border: 1px solid #d6a394; border-radius: 10px; }
.briefing-result { display: grid; gap: 10px; }
.briefing-summary { margin: 0; padding: 14px 16px; font-size: clamp(17px, 2.2vw, 22px); font-weight: 700; background: var(--paper-card); border: 1px solid var(--paper-line); border-left: 5px solid var(--fox-gold); border-radius: 12px; }
.briefing-warnings { padding: 12px 14px; color: #8f2f1c; background: color-mix(in srgb, #f4dfd7 78%, var(--paper-card)); border: 1px solid #cf8f7f; border-left: 5px solid #b0492e; border-radius: 12px; }
.briefing-warnings ul { margin: 6px 0 0; padding-left: 18px; display: grid; gap: 4px; font-size: 13px; }
.briefing-card { padding: 14px 16px; background: var(--paper-card); border: 1px solid var(--paper-line); border-radius: 12px; }
.briefing-card h4 { margin: 0 0 8px; font-size: 15px; }
.briefing-card h4 small { margin-left: 8px; color: var(--ink-dim); font-size: 12px; font-weight: 400; }
.briefing-wanted { margin: 0 0 8px; color: var(--fox-gold-deep); font-size: 12px; }
.briefing-candidates { margin: 0; padding: 0; list-style: none; display: grid; gap: 6px; counter-reset: candidate; }
.briefing-candidates li { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 7px 10px; border: 1px solid var(--paper-line); border-radius: 9px; }
.briefing-candidates li::before { counter-increment: candidate; content: counter(candidate); flex: none; width: 20px; height: 20px; display: grid; place-items: center; color: var(--ink-dim); background: var(--paper-card); border: 1px solid var(--paper-line); border-radius: 50%; font-size: 11px; }
.briefing-candidates strong { margin-right: auto; }
.briefing-tags { display: flex; flex-wrap: wrap; gap: 4px; }
.briefing-tags i { padding: 1px 7px; color: var(--ink-dim); background: var(--paper-card); border: 1px solid var(--paper-line); border-radius: 999px; font-size: 10px; font-style: normal; white-space: nowrap; }
.briefing-tags i.tired { color: #9f3d28; background: color-mix(in srgb, #f4dfd7 70%, var(--paper-card)); border-color: #d8a195; }
.briefing-tags i.injured { color: #8f2f1c; background: color-mix(in srgb, #f4dfd7 78%, var(--paper-card)); border-color: #cf8f7f; font-weight: 700; }
.briefing-empty { margin: 0; color: var(--ink-dim); font-size: 12px; }
.briefing-formation-actions { display: flex; flex-wrap: wrap; align-items: end; gap: 8px; margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--paper-line); }
.briefing-formation-actions label { display: grid; gap: 4px; color: var(--ink-dim); font-size: 12px; }
.briefing-formation-actions select { min-width: 96px; }
.briefing-formation-notice { margin: 8px 0 0; padding: 8px 10px; color: #426b36; background: color-mix(in srgb, #dcebd6 72%, var(--paper-card)); border: 1px solid #a8c59c; border-radius: 8px; font-size: 12px; }
.briefing-formation-notice.failed { color: #9f3d28; background: color-mix(in srgb, #f4dfd7 70%, var(--paper-card)); border-color: #d8a195; }
.briefing-train { margin: 10px 0 0; padding: 8px 10px; color: #426b36; background: color-mix(in srgb, #dcebd6 72%, var(--paper-card)); border: 1px solid #a8c59c; border-radius: 8px; font-size: 12px; }
.briefing-bonus-list { margin: 0; padding: 0; list-style: none; display: grid; gap: 6px; }
.briefing-verdict { padding: 8px 10px; border: 1px solid var(--paper-line); border-left-width: 4px; border-radius: 9px; }
.briefing-verdict header { display: flex; align-items: baseline; gap: 8px; }
.briefing-verdict em { padding: 1px 8px; border: 1px solid var(--paper-line); border-radius: 999px; font-size: 11px; font-style: normal; }
.briefing-verdict small { color: var(--ink-dim); font-size: 11px; }
.briefing-verdict p { margin: 4px 0 0; color: var(--ink-dim); font-size: 12px; }
.briefing-verdict.good { border-left-color: #5b813f; }
.briefing-verdict.good em { color: #426b36; background: color-mix(in srgb, #dcebd6 72%, var(--paper-card)); border-color: #a8c59c; }
.briefing-verdict.warn { border-left-color: var(--fox-gold); }
.briefing-verdict.warn em { color: var(--fox-gold-deep); background: color-mix(in srgb, #f4e8cf 75%, var(--paper-card)); border-color: #d9bd84; }
.briefing-verdict.bad { border-left-color: #b0492e; }
.briefing-verdict.bad em { color: #9f3d28; background: color-mix(in srgb, #f4dfd7 70%, var(--paper-card)); border-color: #d8a195; }
.briefing-verdict.dim { border-left-color: var(--paper-line); opacity: 0.92; }
.briefing-troops { width: 100%; border-collapse: collapse; font-size: 13px; }
.briefing-troops th, .briefing-troops td { padding: 6px 8px; text-align: left; border-bottom: 1px solid var(--paper-line); }
.briefing-troops th { color: var(--ink-dim); font-size: 11px; font-weight: 400; }
.briefing-troops tr:last-child td { border-bottom: 0; }
.briefing-flower { margin: 0; padding-left: 18px; display: grid; gap: 5px; color: var(--ink-dim); font-size: 13px; }
@media (max-width: 700px) {
  .briefing-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .briefing-candidates li { align-items: flex-start; flex-direction: column; gap: 5px; }
  .briefing-candidates li::before { display: none; }
}
@media (max-width: 520px) {
  .briefing-form { padding: 14px; }
  .briefing-fields { grid-template-columns: 1fr; }
}
</style>
