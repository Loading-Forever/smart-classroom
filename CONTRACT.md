# 接口契约（实验三原型，三端共同遵守，修改需三方同步）

## 0. 部署与端口
- 教室：101（智慧教室 101），演示 1 间教室。房间代码 room="101"。
- MQTT Broker：amqtt（纯 Python），127.0.0.1:18883，匿名。启动：`python scripts/run_broker.py`
- 平台后端：FastAPI，http://127.0.0.1:8000，启动：`uvicorn app.main:app --host 127.0.0.1 --port 8000`（在 platform/ 目录下）
- 前端：Vite + Vue3 + ECharts，http://127.0.0.1:5173，`npm run dev`；vite 配置 proxy：/api -> http://127.0.0.1:8000
- 数据库：原型用 SQLite 文件 platform/data/smart_classroom.db；部署时只改 DSN 切 MySQL 8（字段与实验二设计一致）。
- Python 一律用虚拟环境 ~/workspace/.venvs/smart-classroom/bin/python。

## 1. MQTT 主题与消息格式（JSON，时间一律 ISO 8601 北京时间）

> 时间口径（2026-12-05 时区修复）：全系统业务时间统一为北京时间
> （Asia/Shanghai），与机器系统时区无关。网关与后端取时间一律走
> `beijing_time.now_beijing()`（优先 zoneinfo，缺 tzdata 时回落固定 +8），
> 课表时间按北京时间写。数据库 `created_at` 仍是 SQLite 的 `func.now()`
> （UTC），仅作审计列，不参与业务时间比较。
- `classroom/101/sensor/data`（网关 -> 平台，5 秒一条；后端订阅用通配 `classroom/+/sensor/data`，以便冒烟测试用隔离房间 102 发数而不污染 101 的分钟桶，网关只发 101）：
  {"room":"101","ts":"2026-12-02T08:00:00","temperature":22.5,"humidity":45.0,"light":520,"co2":780,"occupancy":12,"smoke":false,"replayed":false}
  字段含义：温度℃、湿度%RH、光照 lux、CO2 ppm、在室人数、烟雾布尔；replayed=true 表示断网后补传。
- `classroom/101/control/cmd`（平台 -> 网关，手动控制与规则下发）：
  {"device":"light","action":"on","params":{"brightness":100},"source":"manual","rule_id":null,"ts":"..."}
  device 取值：light / ac / fresh_air / projector / curtain；action：on / off / set（set 时 params 带目标值，如 ac 目标温度）。
- `classroom/101/control/result`（网关 -> 平台，执行结果）：
  {"device":"light","action":"on","success":true,"source":"rule","rule_id":2,"ts":"..."}
- `classroom/101/rule/config`（平台 -> 网关，规则全量同步，平台每次改规则后发布）：
  {"rules":[{规则对象，见第 3 节}],"ts":"..."}
- `classroom/101/sensor/override`（平台 -> 网关，演示手动设定传感器模拟值）：
  {"metric":"co2","value":1200,"reset":false,"source":"teacher","ts":"..."}；
  metric 取 temperature/humidity/light/co2/occupancy/smoke，reset=true 恢复自动
  （metric 为空表示全部恢复）。设定写入网关 SensorSim 状态后立即做一次规则评估，
  sensor/data 上报与平台入库；人数/烟雾保持设定，其余指标从设定值按闭环模型演化。
- `classroom/101/alarm`（网关 -> 平台，告警事件）：
  {"level":"info|warning|critical","type":"co2_high|light_low|temp_high|temp_low|smoke|empty","message":"CO2 浓度 1120ppm 超过 1000ppm 阈值","value":1120,"ts":"..."}
- `classroom/101/attendance`（网关 -> 平台，考勤事件，模拟）：
  {"student_label":"演示样本-01","result":"matched","confidence":0.93,"ts":"..."}
- `classroom/101/occupancy`（网关 -> 平台，人数变化事件，可选）：
  {"room":"101","occupancy":12,"ts":"..."}
- `classroom/101/focus`（网关 -> 平台，专注度模拟分，每 1 分钟一次，UC09 模拟）：
  {"room":"101","ts":"...","focus_score":0.92,"basis":"occupancy_stability","changes":2,"note":"原型模拟：由在室人数稳定性推导，非真实专注度测量"}
- 课前自检（UC10）：网关在课前准备动作执行前本地自检（MQTT 连通、传感器数据流、规则已加载、5 执行器就绪），结果记入网关本地 control_log；有问题时经 `classroom/101/alarm` 上报一条 warning 告警（type=selfcheck）。

## 2. REST API（后端，统一前缀 /api，返回 {"code":0,"msg":"ok","data":{...}}）
- POST /api/auth/login {username,password} -> {token, role, username}；token 格式 demo-<role>-<username>；其余接口需在 Header 带 Authorization: Bearer <token>（原型级校验：token 非空且前缀 demo- 即可，报告中写明）。
- GET /api/sensor/latest?room=101 -> 最新一条传感器数据
- GET /api/sensor/history?room=101&minutes=60 -> 最近 N 分钟数据（分钟级聚合，平台侧落库时即聚合）
- POST /api/sensor/override {metric,value} 或 {metric,reset:true} / {reset:true} -> 教师/管理员演示设定传感器模拟值（学生 403，范围校验 422）；请求落 control_log 并经 MQTT 下发网关
- GET /api/devices / POST /api/devices / PATCH /api/devices/{id} / DELETE /api/devices/{id}
- GET /api/rules / POST /api/rules / PATCH /api/rules/{id} / DELETE /api/rules/{id}；改规则后后端必须向 classroom/101/rule/config 发布全量规则。
- POST /api/control {device, action, params} -> 手动控制（经 MQTT 下发，返回执行结果查询方式）
- GET /api/alarms?level=&unacked= / PATCH /api/alarms/{id}/ack
- GET /api/attendance?date= / POST /api/attendance/manual {student_label}（教师手动补签）
- GET /api/occupancy/latest?room=101
- GET /api/focus/latest?room=101 / GET /api/focus/history?room=101&minutes=60（专注度模拟分，UC09）
- GET /api/scenes / POST /api/scenes/{id}/apply（扩展 UC07）
- GET /api/health -> {broker_connected: bool, db: "ok", uptime_s: n}

## 3. 规则对象结构（control_rule 表 + MQTT 同步共用）
{"id":1,"name":"CO2超标开新风","enabled":true,"level":"warning",
 "conditions":[{"metric":"co2","operator":">","value":1000,"hysteresis":50}],
 "actions":[{"device":"fresh_air","action":"on","params":{}},
            {"device":"fresh_air","action":"off","params":{},"when":"reset"}]}
- actions 每项可带 when 字段：trigger（默认，条件首次满足时执行）/ reset（复位动作：数值回到复位阈值另一侧、规则复位时执行）。复位动作用来把执行器带回待机态，如 CO2 规则 >1000 开新风、<=950 关新风。没有 when 字段的动作等价于 trigger，老规则行为不变。
- metric 取值：temperature / humidity / light / co2 / occupancy / smoke
- operator：> / < / >= / <= / == / !=；conditions 多条之间为 AND
- duration_s（可选）：条件持续满足该秒数才触发（如无人 10 分钟：metric=occupancy, operator===, value=0, duration_s=600）。计时用数据自带时间戳（sensor/data 的 ts 字段），不用网关处理时钟。
- 迟滞 hysteresis（可选，写在条件里，单位与阈值相同）：已触发的规则只有当数值回到复位阈值另一侧才复位，挡阈值边缘毛刺。以 > 为例，阈值 1000、迟滞 50：数值 > 1000 触发，数值 <= 950 才复位，1000 与 950 之间是保持带；< 与之对称。== / != 无迟滞，复位口径与触发口径相同。种子规则迟滞：R1 50ppm（复位 <=950）、R2 50lux（复位 >=350）、R3 1℃（复位 <=25）、R4 1℃（复位 >=19）。
- 容错 grace_ticks（可选，写在规则里，单位为连续不满足的读数条数）：持续计时中的规则允许连续 grace_ticks 条读数不满足而不归零计时，超过才归零。R5 grace_ticks=2（人数偶尔跳变 1~2 条读数不打断 600 秒计时）。
- 响应时延：阈值规则 duration_s 为空，数据一到达就评估执行；演示手动设定（sensor/override）后网关用设定值做一次即时评估并立刻下发动作，不再等下一个采集周期；看板 1 秒刷新一次执行器状态。
- 种子规则（6 条，对应已确认阈值）：R1 CO2>1000 开新风+warning 告警，<=950 关新风（复位动作）；R2 光照<300 开灯（不设复位动作：灯光本身会抬高光照，加了会在 300~350 之间自激开关）；R3 温度>26 开空调制冷 24℃，<=25 关空调；R4 温度<18 开空调制热 24℃，>=19 关空调；R5 无人 10 分钟关灯关空调；R6 烟雾检出 critical 告警+开新风（不设复位动作，避免与 R1 抢新风）。

## 4. 数据库（12 张表，SQLAlchemy 建模，表名与实验二一致）
sys_user, classroom, schedule, device, sensor_data, control_rule, attendance_record, focus_record, alarm_record, control_log, occupancy_record, scene_mode。
- sensor_data 平台侧只存分钟级聚合（avg/min/max 各指标 + 样本数）；网关本地缓冲库存原始 5 秒数据。
- 种子数据：用户 admin/admin123（管理员）、teacher/teacher123（任课教师）、student/student123（学生）；教室 101；设备 10 个（5 传感器 + 5 执行器）；课表 1 周示例；6 条种子规则；2 个情景模式（上课模式/下课模式）。

## 5. 网关行为要点
- 传感器模拟每 5 秒生成一条数据；场景模式由环境变量 SCENARIO 控制：normal（默认）/ co2-high / light-low / smoke / empty；另支持 --scenario 参数。
- 规则引擎本地跑：读 gateway/rules.json（平台下发时更新），每条数据都评估；触发后执行执行器模拟（维护一份执行器状态）、写本地 control_log、发 control/result 与 alarm。
- 断网自治：MQTT 断线时继续本地采集+规则执行，数据写入 gateway/data/buffer.db；重连后按时间顺序补传（replayed=true），并在日志中打印补传条数。
- 课前准备调度器（扩展 UC11）：读 schedule 表/本地课表，每节课前 20 分钟触发准备流程（开教学软件模拟 + 预调环境），可通过环境变量 PREP_DEMO_MINUTES=1 调成“课前 1 分钟”便于演示。
- 人脸考勤（UC08 模拟）：演示样本库 5 条占位条目，模拟比对分数 0.85~0.98，随机 5% 识别失败走教师手动补签；报告中写明原型模拟。

## 6. 前端要点
- 页面：/login、/（监控大屏）、/devices、/rules、/alarms、/attendance；顶部显示教室、时间、登录角色。
- 大屏：当前值卡片（温度/湿度/光照/CO2/人数/烟雾/课堂专注度模拟分）+ ECharts 实时折线（温度、CO2、光照三条线，2 秒轮询 /api/sensor/history 刷新）+ 执行器状态 + 最新告警。教师/管理员每个传感器卡片旁有“调节”按钮，可输入数值点“确定”、一键越阈值、取消或恢复自动；学生只读不显示。
- 规则页：表格列出规则，支持新增/编辑/启用开关/删除；调用后端 /api/rules。
- 登录页：三个演示账号一键填入按钮。
