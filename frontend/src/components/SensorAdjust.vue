<template>
  <div class="sensor-adjust">
    <button type="button" class="btn btn-sm sensor-adjust-toggle" @click="open = !open">
      {{ open ? '收起' : '调节' }}
    </button>
    <div v-if="open" class="sensor-adjust-panel">
      <template v-if="metric === 'smoke'">
        <button type="button" class="btn btn-sm btn-danger" :disabled="busy" @click="apply(true)">触发烟雾</button>
        <button type="button" class="btn btn-sm" :disabled="busy" @click="apply(false)">烟雾正常</button>
      </template>
      <template v-else>
        <input v-model.number="draft" type="number" :min="min" :max="max" :step="step"
               :aria-label="label + '设定值'" @keyup.enter="apply(draft)" />
        <span class="sensor-adjust-unit">{{ unit }}</span>
        <button type="button" class="btn btn-sm btn-primary" :disabled="busy" @click="apply(draft)">确定</button>
        <button v-if="preset !== null" type="button" class="btn btn-sm" :disabled="busy" @click="apply(preset)">
          {{ presetLabel }}
        </button>
      </template>
      <button type="button" class="btn btn-sm" :disabled="busy" @click="resetAuto">恢复自动</button>
      <button type="button" class="btn btn-sm" :disabled="busy" @click="open = false">取消</button>
      <span v-if="message" class="sensor-adjust-msg">{{ message }}</span>
    </div>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { post, showError } from '../api.js'

const props = defineProps({
  metric: { type: String, required: true },
  label: { type: String, required: true },
  current: { type: [Number, Boolean], default: null },
  unit: { type: String, default: '' },
  min: { type: Number, default: 0 },
  max: { type: Number, default: 100 },
  step: { type: Number, default: 1 },
  preset: { type: Number, default: null },
  presetLabel: { type: String, default: '一键越阈值' },
})
const emit = defineEmits(['applied'])
const open = ref(false)
const busy = ref(false)
const draft = ref(typeof props.current === 'number' ? props.current : props.preset)
const message = ref('')

watch(() => props.current, (v) => {
  if (!open.value && typeof v === 'number') draft.value = Math.round(v * 10) / 10
})

async function send(body, text) {
  busy.value = true
  message.value = ''
  try {
    const data = await post('/api/sensor/override', body)
    if (data && data.published === false) throw new Error('MQTT 未连接，设定未下发到网关')
    message.value = text + '，已存入后端并下发网关'
    emit('applied')
  } catch (e) {
    showError(e)
  } finally {
    busy.value = false
  }
}

function apply(value) {
  if (props.metric !== 'smoke' && (typeof value !== 'number' || !Number.isFinite(value))) {
    showError(new Error('请输入有效数值'))
    return
  }
  send({ metric: props.metric, value }, '已下发，下一帧生效')
}

function resetAuto() {
  send({ metric: props.metric, reset: true }, '已恢复自动')
}
</script>
