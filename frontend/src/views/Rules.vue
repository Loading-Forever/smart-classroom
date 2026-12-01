<template>
  <div>
    <div class="page-head">
      <h2>规则配置</h2>
      <button class="btn btn-primary" @click="openNew">+ 新增规则</button>
    </div>
    <p class="muted small">多条条件之间为 AND 关系；条件持续满足 duration_s 秒才触发。修改规则后后端向网关同步全量规则。</p>
    <p class="err" v-if="err">{{ err }}</p>

    <div class="card">
      <p class="muted small" v-if="!rules.length">暂无规则</p>
      <table class="table" v-else>
        <thead><tr><th>名称</th><th>条件</th><th>动作</th><th>告警等级</th><th>启用</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="r in rules" :key="r.id">
            <td>{{ r.name }}</td>
            <td>{{ condText(r.conditions) }}</td>
            <td>{{ actionText(r.actions) }}</td>
            <td><span class="badge" :class="'lv-' + (r.level || 'info')">{{ levelLabel(r.level) }}</span></td>
            <td>
              <label class="switch">
                <input type="checkbox" :checked="!!r.enabled" @change="toggle(r, $event.target.checked)" />
                <span>{{ r.enabled ? '已启用' : '已停用' }}</span>
              </label>
            </td>
            <td>
              <button class="btn btn-sm" @click="openEdit(r)">编辑</button>
              <button class="btn btn-sm btn-danger" @click="removeRule(r)">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 新增 / 编辑弹窗 -->
    <div class="modal-mask" v-if="showModal" @click.self="showModal = false">
      <div class="modal card">
        <h3>{{ editingId ? '编辑规则' : '新增规则' }}</h3>
        <form @submit.prevent="save">
          <label>规则名称
            <input v-model="form.name" placeholder="如 CO2超标开新风" required />
          </label>
          <label>告警等级
            <select v-model="form.level">
              <option value="info">提示</option>
              <option value="warning">警告</option>
              <option value="critical">严重</option>
            </select>
          </label>
          <label class="check"><input type="checkbox" v-model="form.enabled" /> 启用</label>

          <h4>条件（AND）</h4>
          <div class="cond-row" v-for="(c, i) in form.conditions" :key="i">
            <select v-model="c.metric">
              <option value="temperature">温度</option>
              <option value="humidity">湿度</option>
              <option value="light">光照</option>
              <option value="co2">CO₂</option>
              <option value="occupancy">在室人数</option>
              <option value="smoke">烟雾</option>
            </select>
            <select v-model="c.operator">
              <option value=">">&gt;</option>
              <option value="<">&lt;</option>
              <option value=">=">&ge;</option>
              <option value="<=">&le;</option>
              <option value="==">==</option>
              <option value="!=">!=</option>
            </select>
            <input v-model.number="c.value" type="number" step="any" placeholder="阈值" required />
            <input v-model.number="c.duration_s" type="number" min="0" placeholder="持续秒数（可选）" />
            <button type="button" class="btn btn-sm btn-danger" @click="form.conditions.splice(i, 1)">删</button>
          </div>
          <button type="button" class="btn btn-sm" @click="form.conditions.push({ metric: 'co2', operator: '>', value: 1000, duration_s: null })">+ 添加条件</button>

          <h4>动作</h4>
          <div class="cond-row" v-for="(a, i) in form.actions" :key="'a' + i">
            <select v-model="a.device">
              <option value="light">灯光</option>
              <option value="ac">空调</option>
              <option value="fresh_air">新风 / 风扇</option>
              <option value="projector">投影</option>
              <option value="curtain">幕布</option>
            </select>
            <select v-model="a.action">
              <option value="on">开</option>
              <option value="off">关</option>
              <option value="set">设置目标值</option>
            </select>
            <input v-model="a.paramsText" placeholder='参数 JSON，如 {"target_temp": 24}' />
            <button type="button" class="btn btn-sm btn-danger" @click="form.actions.splice(i, 1)">删</button>
          </div>
          <button type="button" class="btn btn-sm" @click="form.actions.push({ device: 'fresh_air', action: 'on', paramsText: '{}' })">+ 添加动作</button>

          <div class="modal-actions">
            <button class="btn btn-primary" type="submit" :disabled="saving">{{ saving ? '保存中…' : '保 存' }}</button>
            <button class="btn" type="button" @click="showModal = false">取消</button>
          </div>
        </form>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { get, post, patch, del, asArray, showError } from '../api.js'

const rules = ref([])
const err = ref('')
const showModal = ref(false)
const editingId = ref(null)
const saving = ref(false)
const form = ref(blankForm())

const METRIC_LABEL = { temperature: '温度', humidity: '湿度', light: '光照', co2: 'CO₂', occupancy: '在室人数', smoke: '烟雾' }
const DEVICE_LABEL = { light: '灯光', ac: '空调', fresh_air: '新风', projector: '投影', curtain: '幕布' }

function blankForm() {
  return {
    name: '', level: 'warning', enabled: true,
    conditions: [{ metric: 'co2', operator: '>', value: 1000, duration_s: null }],
    actions: [{ device: 'fresh_air', action: 'on', paramsText: '{}' }],
  }
}
function levelLabel(l) { return l === 'critical' ? '严重' : l === 'warning' ? '警告' : '提示' }
function condText(conds) {
  return (conds || []).map((c) => {
    let s = `${METRIC_LABEL[c.metric] || c.metric} ${c.operator} ${c.value}`
    if (c.duration_s) s += `（持续 ${c.duration_s}s）`
    return s
  }).join(' 且 ')
}
function actionText(actions) {
  return (actions || []).map((a) => `${DEVICE_LABEL[a.device] || a.device} ${a.action === 'on' ? '开' : a.action === 'off' ? '关' : '设置'}`).join('；')
}
function parseParams(text) {
  if (!text || !text.trim()) return {}
  try { return JSON.parse(text) } catch { throw new Error('动作参数不是合法 JSON：' + text) }
}

async function load() {
  err.value = ''
  try { rules.value = asArray(await get('/api/rules')) }
  catch (e) { err.value = e.message }
}
function openNew() { editingId.value = null; form.value = blankForm(); showModal.value = true }
function openEdit(r) {
  editingId.value = r.id
  form.value = {
    name: r.name, level: r.level || 'warning', enabled: !!r.enabled,
    conditions: (r.conditions || []).map((c) => ({ metric: c.metric, operator: c.operator, value: c.value, duration_s: c.duration_s ?? null })),
    actions: (r.actions || []).map((a) => ({ device: a.device, action: a.action, paramsText: JSON.stringify(a.params || {}) })),
  }
  if (!form.value.conditions.length) form.value.conditions.push({ metric: 'co2', operator: '>', value: 1000, duration_s: null })
  if (!form.value.actions.length) form.value.actions.push({ device: 'fresh_air', action: 'on', paramsText: '{}' })
  showModal.value = true
}
async function save() {
  saving.value = true
  try {
    const payload = {
      name: form.value.name,
      level: form.value.level,
      enabled: form.value.enabled,
      conditions: form.value.conditions.map((c) => {
        const cond = { metric: c.metric, operator: c.operator, value: c.value }
        if (c.duration_s) cond.duration_s = c.duration_s
        return cond
      }),
      actions: form.value.actions.map((a) => ({ device: a.device, action: a.action, params: parseParams(a.paramsText) })),
    }
    if (editingId.value) await patch(`/api/rules/${editingId.value}`, payload)
    else await post('/api/rules', payload)
    showModal.value = false
    await load()
  } catch (e) { showError(e) } finally { saving.value = false }
}
async function toggle(r, enabled) {
  try { await patch(`/api/rules/${r.id}`, { enabled }); r.enabled = enabled }
  catch (e) { showError(e); await load() }
}
async function removeRule(r) {
  if (!confirm(`确定删除规则「${r.name}」吗？`)) return
  try { await del(`/api/rules/${r.id}`); await load() }
  catch (e) { showError(e) }
}
onMounted(load)
</script>
