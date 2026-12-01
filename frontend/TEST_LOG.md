# 前端测试记录（智慧教室 101，Vite + Vue 3 + ECharts）

测试时间：2026-12-01 12:30–12:50（北京时间）。后端在测试中途由后端端启动（首次 curl 时后端未就绪，见第 2 节）。

## 1. npm install / npm run build

- `npm install`：成功，`added 35 packages in 34s`。
- `npm run build`：通过（修正后最终版再跑一次同样通过）：
  ```
  > smart-classroom-frontend@0.1.0 build
  > vite build
  vite v5.4.21 building for production...
  ✓ 588 modules transformed.
  dist/index.html                     0.41 kB │ gzip:   0.34 kB
  dist/assets/index-BAiBSk_8.css      5.65 kB │ gzip:   1.80 kB
  dist/assets/index-Dk5BfBcv.js   1,159.48 kB │ gzip: 391.39 kB
  (!) Some chunks are larger than 500 kB after minification.（仅警告，ECharts 体积所致，构建成功）
  ✓ built in 8.95s
  ```
  修正后最终构建：`✓ built in 8.03s`，产物 `dist/assets/index-Du4l0pgx.js 1,160.57 kB`。

## 2. npm run dev + curl

- `npm run dev`：`VITE v5.4.21 ready in 1232 ms`，`Local: http://127.0.0.1:5173/`。
- `curl http://127.0.0.1:5173/` → HTTP 200，398 字节，返回 index.html（含 `<div id="app">` 与 `/src/main.js`）。
- `curl http://127.0.0.1:5173/login`、`/devices` → 各 HTTP 200（SPA 路由由 Vite 兜底返回 index.html）。
- `curl http://127.0.0.1:5173/api/health` → HTTP 200，`{"code":0,"msg":"ok","data":{"broker_connected":true,"db":"ok","uptime_s":6}}`，proxy 正常工作。
- 注意：测试开始时（12:3x 初）后端尚未启动，`curl http://127.0.0.1:8000/api/health` 连接失败；数分钟后后端端启动成功（uptime 从 6s 起计），后续全部接口联调均走 5173 proxy 完成。

## 3. 逐页自查：接口返回结构验证（全部经 5173 proxy，Bearer token 登录后）

登录：`POST /api/auth/login {admin, admin123}` → `{"code":0,"msg":"ok","data":{"token":"demo-admin-admin","role":"admin","username":"admin"}}`。

| 页面 | 接口 | 实测返回结构 | 结论 |
|---|---|---|---|
| /login | POST /api/auth/login | token/role/username，token 形如 demo-admin-admin | 通过 |
| /（大屏） | GET /api/sensor/latest?room=101 | 初期 `data:null`（网关未推送）；网关启动后为**分钟级聚合**：`{room, minute_ts, temperature:{avg,min,max}, humidity:{...}, light:{...}, co2:{...}, sample_count, replayed_count}`，**无 occupancy/smoke 字段** | 通过，已按聚合结构适配（见“发现的问题”） |
| /（大屏） | GET /api/sensor/history?room=101&minutes=60 | 同上聚合对象数组；实测 1 条（temperature avg 23.0、co2 avg 833.3、light avg 520） | 通过，折线图取 avg |
| /（大屏） | GET /api/occupancy/latest?room=101 | `{room:"101", occupancy:12, ts:"2026-12-01T12:39:09"}` | 通过，在室人数由此取 |
| /（大屏） | GET /api/devices | 10 条：`{id, code, name, category: sensor/actuator, kind, room:"101", status:"online", state:"on"/"off"}`；执行器 code 恰为 light/ac/fresh_air/projector/curtain | 通过，执行器按 code 精确匹配 |
| /（大屏） | POST /api/control {device:"light", action:"on"} | `{"code":0,"msg":"ok","data":{"log_id":2,"status":"pending","published":true}}`；随后 GET /devices 显示 light state 由 off → on | 通过 |
| /（大屏） | GET /api/alarms?unacked=true | `data:[]`（当时无告警） | 通过，空列表正常展示“暂无未确认告警” |
| /devices | POST /api/devices | 初版 payload（name/type/location/room）被 422 拒绝：`code`、`kind` 为必填字段；修正后 payload（name/code/category/kind/room）成功创建 id=11，列表 11 条；随后 DELETE 恢复 10 条 | 通过，已按真实字段修正表单 |
| /devices | DELETE /api/devices/{id} | `{"code":0,"msg":"ok","data":{"deleted":11}}` | 通过 |
| /rules | GET /api/rules | 6 条种子规则；conditions 为 `[{metric, operator, value}]`，duration_s 在**条件内可选**、规则顶层亦有 `duration_s: null` | 通过 |
| /rules | POST /api/rules | 含条件内 `duration_s: 600` 的测试规则创建成功（id=7），原样回显；PATCH /rules/7 `{enabled:false}` 成功；DELETE /rules/7 → `{"deleted":7}`，规则数恢复 6 | 通过 |
| /alarms | PATCH /api/alarms/999/ack | 不存在 id 返回 `{"detail":"告警不存在"}`（HTTP 404 风格，非 {code,msg,data} 信封） | 注意：api.js 收到非信封 JSON 会直接返回原对象、不抛错；确认按钮仅在真实告警上点击，实测联调时无真实告警可点，**告警确认的成功路径未实测**（待网关触发真实告警后补测） |
| /alarms | GET /api/alarms | `data:[]` | 通过 |
| /attendance | POST /api/attendance/manual {student_label:"演示样本-01"} | `{"code":0,"data":{"id":1,"student_label":"演示样本-01","result":"matched","confidence":null,"source":"manual","date":"2026-12-01","ts":"..."}}` | 通过 |
| /attendance | GET /api/attendance?date=2026-12-01 | 返回 2 条记录（含手动补签；另 1 条疑似网关模拟识别事件，时间 12:39:25） | 通过 |

测试数据清理：测试规则 id=7 已删除（规则恢复 6 条）；测试设备 id=11 已删除（设备恢复 10 条）；灯光控制测试后又发了一次 off 恢复（log_id=7，status pending，由网关回执更新状态）。考勤手动补签产生的 2 条 2026-12-01 记录保留在库中（真实业务数据，未删除）。

## 4. 发现的问题与修正（联调中发现，均已修）

1. **sensor/latest、history 返回分钟级聚合而非扁平数值**（CONTRACT 未写明聚合形态）：temperature 等字段是 `{avg,min,max}`，无 occupancy/smoke。修正：Dashboard 增加 `num()` 归一化（取 avg，兼容扁平数值）；`latest` 为 null 时用 `{}` 兜底（否则模板访问会报错）；在室人数改调 `/api/occupancy/latest`；烟雾状态取 `smoke_sensor` 设备 state。
2. **执行器匹配误用 includes**：`light_sensor`.includes('light') 会把灯光执行器错配成光照传感器。修正：按 code 精确匹配。
3. **设备 status/state 语义混淆**：`status` 是在线状态（online/offline），`state` 才是开关（on/off）。修正：isOn 与状态徽标以 `state` 为准，`status` 仅作在线展示。
4. **POST /api/devices 必填 code、kind**（CONTRACT 未写明）：初版表单的 name/type/location 被 422 拒绝。修正：表单改为名称 / 设备代码 / 类别（sensor/actuator）/ 种类（kind 下拉），提交 `{name, code, category, kind, room:"101"}`；表格位置列显示 `教室 + room`。
5. **规则 duration_s 位置**：实测条件内 `duration_s` 被原样接受并回显，表单保持 CONTRACT 第 3 节写法（条件内可选 duration_s），与后端一致。

## 5. 已知问题（未解决 / 待补测）

1. **告警确认成功路径未实测**：联调期间后端无任何告警，PATCH /api/alarms/{id}/ack 只测到不存在 id 的 404 响应（`{"detail":"告警不存在"}`，非信封格式，api.js 对此不抛错——前端表现为确认后列表不刷新、无报错提示）。待网关触发真实告警后，需在浏览器里点一次“确认”补测。
2. **设备“最近上报”列恒为“—”**：后端设备对象无 last_seen/updated_at/last_report_at 字段，前端已做容错显示。需后端补字段或确认该列改为不展示，由总协调员定。
3. **控制下发为异步 pending**：POST /api/control 返回 `status:"pending"`，执行器 state 靠网关回执更新；前端手动控制后先本地乐观更新开关，2 秒轮询会以 GET /api/devices 的真实 state 纠正。灯光 off 恢复指令发出后、测试结束时 state 仍显示 on（网关回执未到或 pending 中），属后端/网关侧行为，前端只做展示。
4. **ECharts 包体积警告**：构建产物单 chunk 1.16 MB（gzip 391 kB），仅为 chunk 体积警告，不影响构建与运行；原型阶段未做按需引入/分包。
5. **无后端时各页表现**：api.js 在 fetch 失败时抛“网络请求失败：后端未启动或不可达”，各页在页面顶部红色条展示错误信息，不白屏（登录页在登录按钮下方显示错误）；但未做浏览器实测，仅为代码逻辑推断，待总协调员截图验证。
6. **DeepSeek 交叉复查工具故障**：见 AI_USAGE.md，调用失败，未获得复查意见；代码复查仅靠本人 + 上述真实接口联调。
