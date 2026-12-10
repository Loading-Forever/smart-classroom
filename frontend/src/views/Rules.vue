<template>
  <div>
    <div class="page-head">
      <h2>规则配置</h2>
      <button class="btn btn-primary" v-if="admin" @click="openNew">+ 新增规则</button>
    </div>
    <p class="muted small">多条条件之间为 AND 关系；条件持续满足 duration_s 秒才触发（阈值规则留空即“命中立即执行”）。迟滞写在条件里，复位阈值见条件文本；容错次数只对带持续时间的规则有意义。动作分“触发时”和“复位时”两种：复位动作在数值回到复位阈值另一侧时执行，用来关闭执行器（如 CO₂ &gt;1000 开新风、&lt;=950 关新风）。修改规则后后端向网关同步全量规则。</p>
    <p class="err" v-if="err">{{ err }}</p>

    <div class="card">
      <p class="muted small" v-if="loading">正在加载规则…</p>
      <p class="muted small" v-else-if="!rules.length">暂无规则</p>
      <table class="table" v-else>
        <thead><tr><th>名称</th><th>条件</th><th>动作</th><th>告警等级</th><th>启用</th><th v-if="admin">操作</th></tr></thead>
        <tbody>
          <tr v-for="r in rules" :key="r.id">
            <td>{{ r.name }}</td>
            <td>{{ condText(r) }}</td>
            <td>{{ actionText(r.actions) }}</td>
            <td><span class="badge" :class="'lv-' + (r.level || 'info')">{{ levelLabel(r.level) }}</span></td>
            <td>
              <label class="switch" v-if="admin">
                <input type="checkbox" :checked="!!r.enabled" @change="toggle(r, $event.target.checked)" />
                <span>{{ r.enabled ? '已启用' : '已停用' }}</span>
              </label>
              <span v-else>{{ r.enabled ? '已启用' : '已停用' }}</span>
            </td>
            <td v-if="admin">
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
          <label>持续秒数（整条规则，可选）
            <input v-model.number="form.duration_s" type="number" min="0" placeholder="如 600（无人规则）" />
          </label>
          <label>容错次数（持续计时用，可选）
            <input v-model.number="form.grace_ticks" type="number" min="0" placeholder="如 2（无人规则）" />
          </label>
          <p class="muted small">持续秒数：条件持续满足这么多秒才触发；容错次数：持续计时中允许连续不满足的读数条数，超过才归零计时。两者只对带持续时间的规则（如无人 10 分钟）有意义。</p>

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
            <input v-model.number="c.hysteresis" type="number" min="0" step="any" placeholder="迟滞（可选）" />
            <button type="button" class="btn btn-sm btn-danger" @click="form.conditions.splice(i, 1)">删</button>
          </div>
          <p class="muted small">迟滞：已触发的规则在数值回到复位阈值另一侧才复位，可挡阈值边缘毛刺；如 CO₂ 迟滞 50 表示 &gt;1000 触发、&lt;=950 复位。== / != 条件无迟滞。</p>
          <button type="button" class="btn btn-sm" @click="form.conditions.push({ metric: 'co2', operator: '>', value: 1000, hysteresis: null })">+ 添加条件</button>

          <h4>动作</h4>
          <div class="cond-row" v-for="(a, i) in form.actions" :key="'a' + i">
            <select v-model="a.when">
              <option value="trigger">触发时</option>
              <option value="reset">复位时</option>
            </select>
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
          <p class="muted small">“触发时”在条件首次满足时执行；“复位时”在数值回到复位阈值另一侧时执行，用来关回执行器。例：CO₂ 规则加一条“复位时 新风 关”，即 &gt;1000 开、&lt;=950 关。</p>
          <button type="button" class="btn btn-sm" @click="form.actions.push({ when: 'trigger', device: 'fresh_air', action: 'on', paramsText: '{}' })">+ 添加动作</button>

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
import { get, post, patch, del, asArray, showError, isAdmin } from '../api.js'

const rules = ref([])
const err = ref('')
const loading = ref(false)
const showModal = ref(false)
const editingId = ref(null)
const saving = ref(false)
const form = ref(blankForm())
// 规则增删改与启用/停用只归管理员（实验一 UC04），教师与学生只读
const admin = isAdmin()

const METRIC_LABEL = { temperature: '温度', humidity: '湿度', light: '光照', co2: 'CO₂', occupancy: '在室人数', smoke: '烟雾' }
const DEVICE_LABEL = { light: '灯光', ac: '空调', fresh_air: '新风', projector: '投影', curtain: '幕布' }

function blankForm() {
  return {
    name: '', level: 'warning', enabled: true,
    duration_s: null, grace_ticks: 0,
    conditions: [{ metric: 'co2', operator: '>', value: 1000, hysteresis: null }],
    actions: [{ when: 'trigger', device: 'fresh_air', action: 'on', paramsText: '{}' }],
  }
}
function levelLabel(l) { return l === 'critical' ? '严重' : l === 'warning' ? '警告' : '提示' }
// 迟滞复位阈值：> 触发 1000、迟滞 50 -> 复位 <= 950；< 触发 300、迟滞 50 -> 复位 >= 350
function resetText(c) {
  if (c.hysteresis === undefined || c.hysteresis === null || c.hysteresis === '') return ''
  const h = Number(c.hysteresis)
  if (!h) return ''
  const v = Number(c.value)
  if (c.operator === '>') return `（复位 <= ${v - h}）`
  if (c.operator === '>=') return `（复位 < ${v - h}）`
  if (c.operator === '<') return `（复位 >= ${v + h}）`
  if (c.operator === '<=') return `（复位 > ${v + h}）`
  return ''
}
function condText(r) {
  const s = (r.conditions || []).map((c) => {
    return `${METRIC_LABEL[c.metric] || c.metric} ${c.operator} ${c.value}${resetText(c)}`
  }).join(' 且 ')
  return r.duration_s ? `${s}（持续 ${r.duration_s}s）` : s
}
function actionText(actions) {
  const fmt = (a) => `${DEVICE_LABEL[a.device] || a.device} ${a.action === 'on' ? '开' : a.action === 'off' ? '关' : '设置'}`
  const trig = (actions || []).filter((a) => a.when !== 'reset').map(fmt).join('；')
  const rst = (actions || []).filter((a) => a.when === 'reset').map(fmt).join('；')
  if (!rst) return trig || '—'
  return `${trig || '—'}（复位：${rst}）`
}
function parseParams(text) {
  if (!text || !text.trim()) return {}
  try { return JSON.parse(text) } catch { throw new Error('动作参数不是合法 JSON：' + text) }
}

async function load() {
  err.value = ''
  loading.value = true
  try { rules.value = asArray(await get('/api/rules')) }
  catch (e) { err.value = e.message }
  finally { loading.value = false }
}
function openNew() { editingId.value = null; form.value = blankForm(); showModal.value = true }
function openEdit(r) {
  editingId.value = r.id
  form.value = {
    name: r.name, level: r.level || 'warning', enabled: !!r.enabled,
    duration_s: r.duration_s ?? null, grace_ticks: r.grace_ticks ?? 0,
    conditions: (r.conditions || []).map((c) => ({ metric: c.metric, operator: c.operator, value: c.value, hysteresis: c.hysteresis ?? null })),
    actions: (r.actions || []).map((a) => ({ when: a.when === 'reset' ? 'reset' : 'trigger', device: a.device, action: a.action, paramsText: JSON.stringify(a.params || {}) })),
  }
  if (!form.value.conditions.length) form.value.conditions.push({ metric: 'co2', operator: '>', value: 1000, hysteresis: null })
  if (!form.value.actions.length) form.value.actions.push({ when: 'trigger', device: 'fresh_air', action: 'on', paramsText: '{}' })
  showModal.value = true
}
async function save() {
  if (!form.value.name.trim()) { showError(new Error('请填写规则名称')); return }
  if (!form.value.conditions.length) { showError(new Error('至少需要一条条件')); return }
  if (!form.value.actions.length) { showError(new Error('至少需要一条动作')); return }
  saving.value = true
  try {
    const payload = {
      name: form.value.name.trim(),
      level: form.value.level,
      enabled: form.value.enabled,
      duration_s: form.value.duration_s || null,
      grace_ticks: form.value.grace_ticks || 0,
      conditions: form.value.conditions.map((c) => {
        const cond = { metric: c.metric, operator: c.operator, value: c.value }
        if (c.hysteresis) cond.hysteresis = c.hysteresis
        return cond
      }),
      actions: form.value.actions.map((a) => ({ device: a.device, action: a.action, params: parseParams(a.paramsText), when: a.when === 'reset' ? 'reset' : 'trigger' })),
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
