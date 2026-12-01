// 统一 fetch 封装：走 vite proxy（base ''），自动带 Bearer token，
// 统一处理后端 {code, msg, data} 信封；code 非 0 时抛错，由调用方弹提示。
const TOKEN_KEY = 'sc_token'
const USER_KEY = 'sc_user'

export function getToken() { return localStorage.getItem(TOKEN_KEY) }
export function getUser() {
  try { return JSON.parse(localStorage.getItem(USER_KEY) || 'null') } catch { return null }
}
export function saveAuth({ token, role, username }) {
  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(USER_KEY, JSON.stringify({ role, username }))
}
export function clearAuth() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}

export async function api(path, { method = 'GET', body, params } = {}) {
  let url = path
  if (params) {
    const q = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') q.append(k, v)
    })
    const s = q.toString()
    if (s) url += '?' + s
  }
  const headers = { 'Content-Type': 'application/json' }
  const t = getToken()
  if (t) headers.Authorization = 'Bearer ' + t
  let res
  try {
    res = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined })
  } catch (e) {
    throw new Error('网络请求失败：后端未启动或不可达（' + e.message + '）')
  }
  let json
  try { json = await res.json() } catch { throw new Error('后端返回非 JSON（HTTP ' + res.status + '）') }
  if (json && typeof json === 'object' && 'code' in json) {
    if (json.code !== 0) throw new Error(json.msg || ('请求失败 code=' + json.code))
    return json.data
  }
  return json
}

export const get = (p, params) => api(p, { params })
export const post = (p, body) => api(p, { method: 'POST', body })
export const patch = (p, body) => api(p, { method: 'PATCH', body })
export const del = (p) => api(p, { method: 'DELETE' })

// 容错：后端 data 可能是数组，也可能是 {items/records/data/list: [...]}
export function asArray(x) {
  if (Array.isArray(x)) return x
  if (x && typeof x === 'object') {
    for (const k of ['items', 'records', 'data', 'list', 'results']) {
      if (Array.isArray(x[k])) return x[k]
    }
  }
  return []
}

// 统一错误提示（简单 alert；演示原型，不引入 UI 库）
export function showError(e) {
  alert(e && e.message ? e.message : String(e))
}
