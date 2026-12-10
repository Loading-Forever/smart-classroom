<template>
  <div>
    <div class="page-head">
      <h2>{{ isStudent ? '教室 101 · 环境实时看板' : isTeacher ? '授课大屏 · 教室 101' : '监控大屏 · 教室 101' }}</h2>
      <span class="muted" v-if="latestTs">最新数据：{{ latestTs }}（每 2 秒刷新）</span>
      <span class="muted" v-else>正在加载传感器数据…</span>
      <button v-if="canControl" class="btn btn-sm" @click="resetAllSensors">全部恢复自动</button>
    </div>
    <p class="err" v-if="err">{{ err }}</p>

    <!-- 学生端：实时看板——只看 4 个核心数值；设备状态是次要小字，放卡片下面 -->
    <div v-if="isStudent">
      <div class="env-status" :class="{ alert: envStatusAlert }">{{ envStatus }}</div>
      <div class="cards board">
        <div class="card stat" :class="{ alert: tempAlert }">
          <div class="stat-label">温度</div>
          <div class="stat-value">{{ fmt1(temp) }} <span class="unit">°C</span></div>
          <div class="stat-note">正常范围 18–26°C</div>
        </div>
        <div class="card stat">
          <div class="stat-label">湿度</div>
          <div class="stat-value">{{ fmt1(humidity) }} <span class="unit">%RH</span></div>
          <div class="stat-note">相对湿度</div>
        </div>
        <div class="card stat" :class="{ alert: lightAlert }">
          <div class="stat-label">光照</div>
          <div class="stat-value">{{ fmt1(light) }} <span class="unit">lux</span></div>
          <div class="stat-note">低于 300 lux 触发开灯规则</div>
        </div>
        <div class="card stat" :class="{ alert: co2Alert }">
          <div class="stat-label">CO₂</div>
          <div class="stat-value">{{ fmt1(co2) }} <span class="unit">ppm</span></div>
          <div class="stat-note">超过 1000 ppm 告警</div>
        </div>
      </div>
      <div class="card board-devices">
        <span>设备状态：</span>
        <span v-if="!actuators.length" class="muted">暂无执行器数据</span>
        <span v-for="d in actuators" :key="d.key" class="dev-state">{{ d.label }} <b :class="d.on ? 'on' : 'off'">{{ d.on ? '开' : '关' }}</b></span>
      </div>
    </div>

    <!-- 教师端：授课大屏——讲课时在讲台屏上用，一眼能看、一点能按；布局与管理员监控大屏不同 -->
    <div v-else-if="isTeacher">
      <div class="env-status" :class="{ alert: envStatusAlert }">{{ envStatus }}</div>
      <div class="cards board">
        <div class="card stat" :class="{ alert: tempAlert }">
          <div class="stat-label">温度</div>
          <div class="stat-value">{{ fmt1(temp) }} <span class="unit">°C</span></div>
          <div class="stat-note">正常范围 18–26°C</div>
          <SensorAdjust v-if="canControl" metric="temperature" label="温度" :current="temp" unit="°C" :min="10" :max="35" :step="0.5" :preset="30" preset-label="设为30°C" @applied="refresh" />
        </div>
        <div class="card stat">
          <div class="stat-label">湿度</div>
          <div class="stat-value">{{ fmt1(humidity) }} <span class="unit">%RH</span></div>
          <div class="stat-note">相对湿度</div>
          <SensorAdjust v-if="canControl" metric="humidity" label="湿度" :current="humidity" unit="%RH" :min="0" :max="100" :step="1" :preset="80" preset-label="设为80%" @applied="refresh" />
        </div>
        <div class="card stat" :class="{ alert: lightAlert }">
          <div class="stat-label">光照</div>
          <div class="stat-value">{{ fmt1(light) }} <span class="unit">lux</span></div>
          <div class="stat-note">低于 300 lux 触发开灯规则</div>
          <SensorAdjust v-if="canControl" metric="light" label="光照" :current="light" unit="lux" :min="0" :max="2000" :step="10" :preset="200" preset-label="设为200 lux" @applied="refresh" />
        </div>
        <div class="card stat" :class="{ alert: co2Alert }">
          <div class="stat-label">CO₂</div>
          <div class="stat-value">{{ fmt1(co2) }} <span class="unit">ppm</span></div>
          <div class="stat-note">超过 1000 ppm 告警</div>
          <SensorAdjust v-if="canControl" metric="co2" label="CO₂" :current="co2" unit="ppm" :min="400" :max="3000" :step="10" :preset="1200" preset-label="设为1200 ppm" @applied="refresh" />
        </div>
        <div class="card stat">
          <div class="stat-label">在室人数</div>
          <div class="stat-value">{{ occupancy === null ? '—' : occupancy }} <span class="unit">人</span></div>
          <div class="stat-note">无人 10 分钟关灯关空调</div>
          <SensorAdjust v-if="canControl" metric="occupancy" label="在室人数" :current="occupancy" unit="人" :min="0" :max="60" :step="1" :preset="0" preset-label="设为0人" @applied="refresh" />
        </div>
        <div class="card stat" :class="{ alert: smokeAlert }">
          <div class="stat-label">烟雾状态</div>
          <div class="stat-value">{{ smoke === null ? '—' : smoke ? '检出烟雾' : '正常' }}</div>
          <div class="stat-note">烟雾为最高级告警</div>
          <SensorAdjust v-if="canControl" metric="smoke" label="烟雾" :current="smoke" @applied="refresh" />
        </div>
      </div>
      <div class="two-col">
        <div class="card">
          <h3>课堂控制</h3>
          <p class="muted small" v-if="!actuators.length">暂无执行器数据</p>
          <ul class="device-list">
            <li v-for="d in actuators" :key="d.key">
              <span class="dev-name">{{ d.label }}</span>
              <span class="badge" :class="d.on ? 'on' : 'off'">{{ d.on ? '开' : '关' }}</span>
              <button v-if="canControl" class="btn btn-sm" @click="control(d, d.on ? 'off' : 'on')" :disabled="d.busy">
                {{ d.busy ? '执行中…' : d.on ? '关 闭' : '开 启' }}
              </button>
            </li>
          </ul>
        </div>
        <div class="stack">
          <div class="card">
            <h3>最新告警（未确认，前 5 条）</h3>
            <p class="muted small" v-if="!alarms.length">暂无未确认告警</p>
            <ul class="alarm-list">
              <li v-for="a in alarms" :key="a.id" :class="'lv-' + (a.level || 'info')">
                <span class="alarm-level">{{ levelLabel(a.level) }}</span>
                <span class="alarm-msg">{{ a.message || a.content || a.type }}</span>
                <span class="alarm-time">{{ fmtTime(a.ts || a.created_at || a.time) }}</span>
                <button v-if="isTeacher" class="btn btn-sm btn-primary" @click="ackAlarm(a)">确认</button>
              </li>
            </ul>
            <router-link class="link" to="/alarms">查看全部告警 →</router-link>
          </div>
          <div class="card">
            <h3>今日考勤</h3>
            <p>已出勤 {{ attMatched }} 人 · 识别失败 {{ attFailed }} 人</p>
            <p class="muted small" v-if="!attendanceToday.length">今天暂无考勤记录</p>
            <table class="table" v-else>
              <thead><tr><th>时间</th><th>学生标签</th><th>结果</th><th>置信度</th></tr></thead>
              <tbody>
                <tr v-for="(r, i) in attendanceToday.slice(0, 5)" :key="r.id || i">
                  <td>{{ fmtTime(r.ts || r.time || r.created_at) }}</td>
                  <td>{{ r.student_label || r.student || '—' }}</td>
                  <td>{{ r.result === 'matched' ? '识别成功' : (r.result || '—') }}</td>
                  <td>{{ r.confidence !== undefined && r.confidence !== null ? (Math.round(r.confidence * 100) + '%') : '—' }}</td>
                </tr>
              </tbody>
            </table>
            <router-link class="link" to="/attendance">去考勤页补签 →</router-link>
          </div>
        </div>
      </div>
    </div>

    <div v-else>
    <!-- 管理员：监控大屏保持原样 -->
    <!-- 当前值卡片：后端返回分钟级聚合 {avg,min,max}，取 avg 展示；无人/烟雾另取 -->
    <div class="cards">
      <div class="card stat" :class="{ alert: tempAlert }">
        <div class="stat-label">温度</div>
        <div class="stat-value">{{ fmt1(temp) }} <span class="unit">°C</span></div>
        <div class="stat-note">正常范围 18–26°C</div>
          <SensorAdjust v-if="canControl" metric="temperature" label="温度" :current="temp" unit="°C" :min="10" :max="35" :step="0.5" :preset="30" preset-label="设为30°C" @applied="refresh" />
      </div>
      <div class="card stat">
        <div class="stat-label">湿度</div>
        <div class="stat-value">{{ fmt1(humidity) }} <span class="unit">%RH</span></div>
        <div class="stat-note">相对湿度</div>
          <SensorAdjust v-if="canControl" metric="humidity" label="湿度" :current="humidity" unit="%RH" :min="0" :max="100" :step="1" :preset="80" preset-label="设为80%" @applied="refresh" />
      </div>
      <div class="card stat" :class="{ alert: lightAlert }">
        <div class="stat-label">光照</div>
        <div class="stat-value">{{ fmt1(light) }} <span class="unit">lux</span></div>
        <div class="stat-note">低于 300 lux 触发开灯规则</div>
          <SensorAdjust v-if="canControl" metric="light" label="光照" :current="light" unit="lux" :min="0" :max="2000" :step="10" :preset="200" preset-label="设为200 lux" @applied="refresh" />
      </div>
      <div class="card stat" :class="{ alert: co2Alert }">
        <div class="stat-label">CO₂</div>
        <div class="stat-value">{{ fmt1(co2) }} <span class="unit">ppm</span></div>
        <div class="stat-note">超过 1000 ppm 告警</div>
          <SensorAdjust v-if="canControl" metric="co2" label="CO₂" :current="co2" unit="ppm" :min="400" :max="3000" :step="10" :preset="1200" preset-label="设为1200 ppm" @applied="refresh" />
      </div>
      <div class="card stat">
        <div class="stat-label">在室人数</div>
        <div class="stat-value">{{ occupancy === null ? '—' : occupancy }} <span class="unit">人</span></div>
        <div class="stat-note">无人 10 分钟关灯关空调</div>
          <SensorAdjust v-if="canControl" metric="occupancy" label="在室人数" :current="occupancy" unit="人" :min="0" :max="60" :step="1" :preset="0" preset-label="设为0人" @applied="refresh" />
      </div>
      <div class="card stat" :class="{ alert: smokeAlert }">
        <div class="stat-label">烟雾状态</div>
        <div class="stat-value">{{ smoke === null ? '—' : smoke ? '检出烟雾' : '正常' }}</div>
        <div class="stat-note">烟雾为最高级告警</div>
          <SensorAdjust v-if="canControl" metric="smoke" label="烟雾" :current="smoke" @applied="refresh" />
      </div>
      <div class="card stat">
        <div class="stat-label">课堂专注度（模拟）</div>
        <div class="stat-value">{{ focusScore === null ? '—' : Math.round(focusScore * 100) }} <span class="unit">分</span></div>
        <div class="stat-note">模拟分，由在室人数稳定性推导</div>
      </div>
    </div>

    <!-- 实时折线图 -->
    <div class="card chart-card">
      <h3>实时趋势（近 60 分钟，分钟级均值）</h3>
      <div ref="chartEl" class="chart"></div>
      <p class="muted small">温度（°C）· CO₂（ppm）· 光照（lux），数据来自 /api/sensor/history?minutes=60</p>
    </div>

    <!-- 执行器 + 最新告警 -->
    <div class="two-col">
      <div class="card">
        <h3>执行器状态</h3>
        <p class="muted small" v-if="!actuators.length">暂无执行器数据</p>
        <ul class="device-list">
          <li v-for="d in actuators" :key="d.key">
            <span class="dev-name">{{ d.label }}</span>
            <span class="badge" :class="d.on ? 'on' : 'off'">{{ d.on ? '开' : '关' }}</span>
            <button v-if="canControl" class="btn btn-sm" @click="control(d, d.on ? 'off' : 'on')" :disabled="d.busy">
              {{ d.busy ? '执行中…' : d.on ? '关 闭' : '开 启' }}
            </button>
          </li>
        </ul>
      </div>
      <div class="card">
        <h3>最新告警（未确认，前 5 条）</h3>
        <p class="muted small" v-if="!alarms.length">暂无未确认告警</p>
        <ul class="alarm-list">
          <li v-for="a in alarms" :key="a.id" :class="'lv-' + (a.level || 'info')">
            <span class="alarm-level">{{ levelLabel(a.level) }}</span>
            <span class="alarm-msg">{{ a.message || a.content || a.type }}</span>
            <span class="alarm-time">{{ fmtTime(a.ts || a.created_at || a.time) }}</span>
            <button v-if="isTeacher" class="btn btn-sm btn-primary" @click="ackAlarm(a)">确认</button>
          </li>
        </ul>
        <router-link class="link" to="/alarms">查看全部告警 →</router-link>
      </div>
    </div>

    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import * as echarts from 'echarts'
import { get, post, patch, asArray, showError, canOperate, currentRole } from '../api.js'
import SensorAdjust from '../components/SensorAdjust.vue'

// 手动开关执行器是课堂操作（实验一 UC07：任课教师），学生只读，不显示开关按钮
const canControl = canOperate()

// 大屏按角色分流（2026-12-07 用户要求）：学生只看实时看板（4 个核心数值）；
// 教师是授课大屏——讲课时在讲台屏上用，大数字 + 课堂控制 + 告警确认 + 今日考勤，
// 布局与管理员监控大屏不同（管理员：7 张小卡片 + 趋势图 + 执行器/告警两列，保持原样）。
const isStudent = currentRole() === 'student'
const isTeacher = currentRole() === 'teacher'

const latest = ref({})
const occupancy = ref(null)
const smoke = ref(null)
const focusScore = ref(null)
const err = ref('')
const alarms = ref([])
const actuators = ref([])
const chartEl = ref(null)
let chart = null
let timer = null

const ACTUATOR_DEFS = [
  { code: 'light', label: '灯光' },
  { code: 'ac', label: '空调' },
  { code: 'fresh_air', label: '新风 / 风扇' },
  { code: 'projector', label: '投影' },
  { code: 'curtain', label: '幕布' },
]

// 后端 sensor 接口返回分钟级聚合：metric 为 {avg,min,max}；同时兼容扁平数值
function num(v) {
  if (v === undefined || v === null) return null
  if (typeof v === 'object') return typeof v.avg === 'number' ? v.avg : null
  return typeof v === 'number' ? v : null
}
const exact = ref({})
const temp = computed(() => exact.value.temperature ?? num(latest.value.temperature))
const humidity = computed(() => exact.value.humidity ?? num(latest.value.humidity))
const light = computed(() => exact.value.light ?? num(latest.value.light))
const co2 = computed(() => exact.value.co2 ?? num(latest.value.co2))
const latestTs = computed(() => fmtTime(latest.value.minute_ts || latest.value.ts || latest.value.time || latest.value.created_at))
const tempAlert = computed(() => temp.value !== null && (temp.value < 18 || temp.value > 26))
const co2Alert = computed(() => co2.value !== null && co2.value > 1000)
const lightAlert = computed(() => light.value !== null && light.value < 300)
const smokeAlert = computed(() => smoke.value === true)

// 学生看板总体状态：只由已有阈值推导，不加新接口
const envStatus = computed(() => {
  if (smokeAlert.value) return '烟雾告警，请立即告知老师'
  if (co2Alert.value) return 'CO₂ 偏高'
  if (tempAlert.value) return '温度偏离舒适范围'
  if (lightAlert.value) return '光照偏暗'
  return '环境正常'
})
const envStatusAlert = computed(() => smokeAlert.value || co2Alert.value || tempAlert.value || lightAlert.value)

// 教师端今日考勤（调考勤列表接口取当天记录；不加新接口）
const attendanceToday = ref([])
const attMatched = computed(() => attendanceToday.value.filter((r) => r.result === 'matched').length)
const attFailed = computed(() => attendanceToday.value.filter((r) => r.result && r.result !== 'matched').length)
function todayStr() {
  const d = new Date()
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function fmt1(v) { return v === null || v === undefined ? '—' : Math.round(v * 10) / 10 }
function fmtTime(v) {
  if (!v) return ''
  const d = new Date(v)
  if (isNaN(d)) return String(v)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
function levelLabel(l) {
  return l === 'critical' ? '严重' : l === 'warning' ? '警告' : '提示'
}
// 设备 state 字段才是开关状态（status 字段是在线状态 online/offline）
function isOn(d) {
  const s = d.state ?? d.status
  if (typeof s === 'boolean') return s
  if (typeof s === 'string') return ['on', 'ON', '开启', '1'].includes(s)
  return false
}

async function refresh() {
  try {
    const [lat, hist, devs, al, occ, foc, att] = await Promise.allSettled([
      get('/api/sensor/latest', { room: '101' }),
      get('/api/sensor/history', { room: '101', minutes: 60 }),
      get('/api/devices'),
      get('/api/alarms', { unacked: true }),
      get('/api/occupancy/latest', { room: '101' }),
      get('/api/focus/latest', { room: '101' }),
      // 今日考勤只给教师取；其他角色不发这条请求
      isTeacher ? get('/api/attendance', { date: todayStr() }) : Promise.resolve(null),
    ])
    if (lat.status === 'fulfilled') latest.value = lat.value || {}
    if (hist.status === 'fulfilled') updateChart(asArray(hist.value))
    if (occ.status === 'fulfilled' && occ.value) {
      occupancy.value = typeof occ.value.occupancy === 'number' ? occ.value.occupancy : num(latest.value.occupancy)
    } else {
      occupancy.value = num(latest.value.occupancy)
    }
    if (devs.status === 'fulfilled') {
      const list = asArray(devs.value)
      // 执行器按 code 精确匹配（light_sensor 等传感器 code 含 light，不能用 includes）
      actuators.value = ACTUATOR_DEFS.map((def) => {
        const found = list.find((d) => d.code === def.code)
        const prev = actuators.value.find((a) => a.code === def.code)
        return {
          key: def.code, code: def.code, label: def.label,
          id: found ? found.id : null,
          on: found ? isOn(found) : (prev ? prev.on : false),
          busy: false,
        }
      })
      // 烟雾：后端 sensor 聚合无 smoke 字段，取烟雾传感器设备 state
      const parseState = (code, re) => {
        const d = list.find((x) => x.code === code)
        const m = d && String(d.state || '').match(re)
        return m ? Number(m[1]) : null
      }
      const th = list.find((d) => d.code === 'temp_humidity')
      const thm = th && String(th.state || '').match(/([\d.]+)℃(?:\/([\d.]+)%)?/)
      exact.value = {
        temperature: thm ? Number(thm[1]) : null,
        humidity: thm && thm[2] ? Number(thm[2]) : null,
        light: parseState('light_sensor', /([\d.]+)lux/),
        co2: parseState('co2_sensor', /([\d.]+)ppm/),
      }
      const pir = parseState('pir_sensor', /(\d+)人/)
      if (pir !== null) occupancy.value = pir
      const smokeDev = list.find((d) => d.code === 'smoke_sensor')
      if (smokeDev) smoke.value = isOn(smokeDev)
      else if (typeof latest.value.smoke === 'boolean') smoke.value = latest.value.smoke
    }
    if (al.status === 'fulfilled') alarms.value = asArray(al.value).slice(0, 5)
    if (foc.status === 'fulfilled' && foc.value && typeof foc.value.focus_score === 'number') {
      focusScore.value = foc.value.focus_score
    }
    if (att.status === 'fulfilled' && att.value) attendanceToday.value = asArray(att.value)
    const failed = [lat, hist, devs, al, occ].filter((r) => r.status === 'rejected')
    err.value = failed.length ? ('部分数据加载失败：' + failed.map((r) => r.reason.message).join('；')) : ''
  } catch (e) {
    err.value = e.message
  }
}

function updateChart(rows) {
  if (!chart) return
  const times = rows.map((r) => {
    const t = fmtTime(r.minute_ts || r.ts || r.time || r.created_at)
    return t ? t.slice(11, 16) : ''
  })
  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { data: ['温度 (°C)', 'CO₂ (ppm)', '光照 (lux)'] },
    grid: { left: 50, right: 50, top: 40, bottom: 30 },
    xAxis: { type: 'category', data: times, boundaryGap: false },
    // 双 Y 轴：左轴 CO2/光照（0~1400），右轴温度（0~40℃）；单轴时温度线会贴在底部看不出变化
    yAxis: [
      { type: 'value', name: 'CO₂ / 光照' },
      { type: 'value', name: '温度 (°C)', min: 0, max: 40 },
    ],
    series: [
      { name: '温度 (°C)', type: 'line', smooth: true, showSymbol: false, yAxisIndex: 1, data: rows.map((r) => num(r.temperature)) },
      { name: 'CO₂ (ppm)', type: 'line', smooth: true, showSymbol: false, data: rows.map((r) => num(r.co2)) },
      { name: '光照 (lux)', type: 'line', smooth: true, showSymbol: false, data: rows.map((r) => num(r.light)) },
    ],
  })
}

async function resetAllSensors() {
  try {
    const data = await post('/api/sensor/override', { reset: true })
    if (data && data.published === false) throw new Error('MQTT 未连接，恢复自动未下发到网关')
    alert('已恢复全部自动模拟')
    refresh()
  } catch (e) { showError(e) }
}

async function control(d, action) {
  d.busy = true
  try {
    await post('/api/control', { device: d.code, action, params: action === 'on' && d.code === 'ac' ? { target_temp: 24 } : {} })
    d.on = action === 'on'
  } catch (e) {
    showError(e)
  } finally {
    d.busy = false
  }
}

// 教师端大屏上的告警 inline 确认（与 Alarms.vue 同一个接口；确认后该条从列表消失）
async function ackAlarm(a) {
  try {
    await patch(`/api/alarms/${a.id}/ack`)
    alarms.value = alarms.value.filter((x) => x.id !== a.id)
  } catch (e) { showError(e) }
}

// 趋势图只给管理员初始化（学生端没有趋势图、教师授课大屏也不要趋势图，chartEl 不存在时 init 会抛错）
function initChart() {
  chart = echarts.init(chartEl.value)
  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { data: ['温度 (°C)', 'CO₂ (ppm)', '光照 (lux)'] },
    grid: { left: 50, right: 50, top: 40, bottom: 30 },
    xAxis: { type: 'category', data: [] },
    yAxis: [
      { type: 'value', name: 'CO₂ / 光照' },
      { type: 'value', name: '温度 (°C)', min: 0, max: 40 },
    ],
    series: [
      { name: '温度 (°C)', type: 'line', smooth: true, yAxisIndex: 1, data: [] },
      { name: 'CO₂ (ppm)', type: 'line', smooth: true, data: [] },
      { name: '光照 (lux)', type: 'line', smooth: true, data: [] },
    ],
  })
  window.addEventListener('resize', () => chart && chart.resize())
}

onMounted(() => {
  if (!isStudent && !isTeacher) initChart()
  refresh()
  // 1 秒一刷：规则命中后执行器状态与读数几乎立刻可见（原先 2 秒，叠加 5 秒采集周期显得迟钝）
  timer = setInterval(refresh, 1000)
})
onUnmounted(() => {
  if (timer) clearInterval(timer)
  if (chart) chart.dispose()
})
</script>
