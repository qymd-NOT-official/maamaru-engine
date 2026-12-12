<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ScriptInfo, ScriptParams } from '../types'
import { canAddStep, newStep, stepProblem, workflowSteps, type JpStep } from '../jpWorkflow'
import { matchesRule } from '../visibility'
import PaperCard from './PaperCard.vue'
import ParamField from './ParamField.vue'

const props = defineProps<{
  scripts: Record<string, ScriptInfo>
  modelValue: ScriptParams
  running: boolean
  busy: boolean
}>()
const emit = defineEmits<{
  'update:modelValue': [value: ScriptParams]
  save: []
  run: []
  stop: []
}>()
const options = computed(() => Object.keys(props.scripts).filter(key => canAddStep(key, props.scripts)))
const choice = ref('')
const steps = computed(() => workflowSteps(props.modelValue.nodes))
const problems = computed(() => steps.value.map(step => stepProblem(step, props.scripts)))
const invalid = computed(() => problems.value.some(Boolean))

function fields(step: JpStep) {
  if (!canAddStep(step.script, props.scripts)) return []
  return props.scripts[step.script].params.filter(field => matchesRule(field.visibleWhen, key => step.params[key]))
}

function setSteps(nodes: JpStep[]) {
  emit('update:modelValue', { nodes })
}

function add() {
  if (options.value.includes(choice.value)) setSteps([...steps.value, newStep(choice.value, props.scripts)])
}

function move(index: number, offset: number) {
  const nodes = [...steps.value]
  const [step] = nodes.splice(index, 1)
  nodes.splice(index + offset, 0, step)
  setSteps(nodes)
}

function update(index: number, key: string, value: unknown) {
  const nodes = [...steps.value]
  const step = nodes[index]
  nodes[index] = { ...step, params: { ...step.params, [key]: value } }
  setSteps(nodes)
}
</script>

<template>
  <PaperCard variant="task" class="jp-workflow">
    <header>
      <div>
        <h2>{{ scripts['jp-workflow'].label }}</h2>
        <p>从上到下依次执行。每一步单独设置，新增时使用默认值，南瓜更新手形预算从 0 开始。</p>
      </div>
      <span class="status" :class="{ running }">{{ running ? '运行中' : steps.length + ' 步' }}</span>
    </header>
    <fieldset :disabled="busy">
      <ol>
        <li v-for="(step, index) in steps" :key="index + '-' + step.script">
          <div class="step-head">
            <h3>{{ index + 1 }} · {{ scripts[step.script]?.label || '不可用的任务' }}</h3>
            <div class="actions">
              <button type="button" class="secondary" :disabled="!index" @click="move(index, -1)">上移</button>
              <button type="button" class="secondary" :disabled="index === steps.length - 1" @click="move(index, 1)">下移</button>
              <button type="button" class="secondary" @click="setSteps(steps.filter((_, i) => i !== index))">移除</button>
            </div>
          </div>
          <p v-if="problems[index]" role="alert">{{ problems[index] }}</p>
          <div v-if="fields(step).length" class="fields">
            <ParamField v-for="field in fields(step)" :key="field.key" :field="field"
              :model-value="step.params[field.key]" @update:model-value="update(index, field.key, $event)" />
          </div>
        </li>
      </ol>
      <div class="add">
        <label class="field">
          <select v-model="choice" aria-label="要添加的任务">
            <option value="" disabled>选择要添加的任务</option>
            <option v-for="key in options" :key="key" :value="key">{{ scripts[key].label }}</option>
          </select>
        </label>
        <button type="button" class="secondary" :disabled="!choice" @click="add">添加步骤</button>
      </div>
    </fieldset>
    <footer>
      <button type="button" class="secondary" :disabled="busy || invalid" @click="emit('save')">保存配置</button>
      <button v-if="running" type="button" class="danger" @click="emit('stop')">紧急停止</button>
      <button v-else type="button" class="primary" :disabled="busy || invalid || !steps.length" @click="emit('run')">开始任务</button>
    </footer>
  </PaperCard>
</template>

<style scoped>
fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
.status { flex-shrink: 0; }
ol { list-style: none; margin: 0; padding: 0; }
li { border-bottom: 1px solid var(--line); padding: 16px 0; }
h3 { font-size: 15px; margin: 0; }
p { line-height: 1.65; }
p[role="alert"] { margin-top: 8px; color: var(--danger, #a33824); }
.step-head, .actions, .add, footer { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.step-head { justify-content: space-between; }
.add { padding: 18px 0; }
.add label { flex: 1 1 165px; min-width: 0; }
.fields { padding-bottom: 0; }
button.secondary { padding: 7px 11px; }
button:disabled { opacity: .5; }
</style>
