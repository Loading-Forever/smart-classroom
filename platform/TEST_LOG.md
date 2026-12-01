# 平台后端测试记录（TEST_LOG.md）

测试时间：2026-12-01 12:39（CST，UTC+8）
测试环境：broker `scripts/run_broker.py`（amqtt，127.0.0.1:18883）+ 后端
`uvicorn app.main:app --host 127.0.0.1 --port 8000`（platform/ 目录下，
`~/workspace/.venvs/smart-classroom/bin/python`，全新空库启动，建表+种子自动完成）。
冒烟脚本：`platform/smoke_test.py`（urllib 标准库做 HTTP，paho-mqtt 做 MQTT 收发；
paho 已在 venv 内，未新装任何包）。

## 启动日志（关键行）

```
MQTT broker running on 127.0.0.1:18883 (amqtt, anonymous)
INFO: Application startup complete.
INFO: Uvicorn running on http://127.0.0.1:8000
2026-12-01 12:39:00,662 INFO smart_classroom: 建表 + 种子数据完成
2026-12-01 12:39:00,666 INFO smart_classroom.mqtt: MQTT 订阅线程已启动
2026-12-01 12:39:00,674 INFO smart_classroom.mqtt: MQTT 已连接 127.0.0.1:18883
2026-12-01 12:39:00,682 INFO smart_classroom.mqtt: 发布全量规则 6 条 -> True
```

## 冒烟测试结果：18 项全部通过（exit 0）

```
[PASS] 1 health 返回 ok status=200 body={'code': 0, 'msg': 'ok', 'data': {'broker_connected': True, 'db': 'ok', 'uptime_s': 13}}
[PASS] 2 登录 admin body={'code': 0, 'msg': 'ok', 'data': {'token': 'demo-admin-admin', 'role': 'admin', 'username': 'admin'}}
[PASS] 2 登录 teacher body={'code': 0, 'msg': 'ok', 'data': {'token': 'demo-teacher-teacher', 'role': 'teacher', 'username': 'teacher'}}
[PASS] 2 登录 student body={'code': 0, 'msg': 'ok', 'data': {'token': 'demo-student-student', 'role': 'student', 'username': 'student'}}
[PASS] 2 无 token 访问 /api/devices 被拒绝 status=401
[PASS] 3 /api/sensor/latest 能看到数据 body={'code': 0, 'msg': 'ok', 'data': {'room': '101', 'minute_ts': '2026-12-01T12:39', 'temperature': {'avg': 23.0, 'min': 22.5, 'max': 23.5}, 'humidity': {'avg': 46.0, 'min': 45.0, 'max': 47.0}, 'light': {'avg': 520.0, 'min': 520.0, 'max': 520.0}, 'co2': {'avg': 833.3333333333334, 'min': 780.0, 'max': 900.0}, 'sample_count': 3, 'replayed_count': 1, 'note': '含补传数据 replayed=true'}}
[PASS] 3 /api/sensor/history 返回聚合序列 n=1
    sqlite3 sensor_data: [('101', '2026-12-01T12:39', 23.0, 22.5, 23.5, 833.3333333333334, 3, 1, '含补传数据 replayed=true')]
[PASS] 3 数据库 sensor_data 有分钟聚合行 rows=[('101', '2026-12-01T12:39', 23.0, 22.5, 23.5, 833.3333333333334, 3, 1, '含补传数据 replayed=true')]
[PASS] 3 /api/occupancy/latest 人数 12 body={'code': 0, 'msg': 'ok', 'data': {'room': '101', 'occupancy': 12, 'ts': '2026-12-01T12:39:09'}}
[PASS] 4 新增测试规则 body={'code': 0, 'msg': 'ok', 'data': {'id': 7, 'name': '冒烟测试规则', ...}}
[PASS] 4 rule/config 收到含新规则的全量规则 rules_n=7
[PASS] 4 删除后 rule/config 全量规则不再含测试规则
[PASS] 5 POST /api/control 返回 log id body={'code': 0, 'msg': 'ok', 'data': {'log_id': 1, 'status': 'pending', 'published': True, 'ts': '2026-12-01T12:39:15'}}
[PASS] 5 control/cmd 收到手动命令 cmd={'device': 'light', 'action': 'on', 'params': {'brightness': 100}, 'source': 'manual', 'rule_id': None, 'ts': '2026-12-01T12:39:15'}
[PASS] 5 control/result 后 control_log 状态变 done log=[{'id': 1, 'device': 'light', 'action': 'on', 'params': {'brightness': 100}, 'source': 'manual', 'rule_id': None, 'status': 'done', 'ts': '2026-12-01T12:39:15', 'result_ts': '2026-12-01T12:39:16'}]
[PASS] 6 /api/alarms 查到新告警 alarms=[{'id': 1, 'room': '101', 'level': 'warning', 'type': 'co2_high', 'message': 'CO2 浓度 1120ppm 超过 1000ppm 阈值', 'value': 1120.0, 'ts': '2026-12-01T12:39:18', 'ack': False, 'ack_at': None}]
[PASS] 6 ack 告警成功 body={'code': 0, 'msg': 'ok', 'data': {'id': 1, ..., 'ack': True, 'ack_at': '2026-12-01T12:39:20'}}
[PASS] 6 ack 后 unacked 不再含它

== 汇总：通过 18 项，失败 0 项 ==
全部通过
```

说明：第 3 项 3 条 sensor/data 发在同一分钟桶内（ts 相同，温度 22.5/23.0/23.5，
CO2 780/820/900，第 3 条 replayed=true），聚合结果 temp avg 23.0/min 22.5/max 23.5、
CO2 avg 833.33、sample_count=3、replayed_count=1、note 含“含补传数据 replayed=true”，
与预期完全一致。

## 补充验证（冒烟脚本之外，curl 实测，均通过）

- `GET /api/rules`：6 条种子规则（CO2超标开新风、光照不足开灯、温度过高空调制冷、
  温度过低空调制热、无人10分钟关灯关空调、烟雾告警开新风）。
- `GET /api/scenes`：上课模式 / 下课模式各 4 条动作。
- `POST /api/scenes/1/apply`：`{"code":0,...,"data":{"scene_id":1,"scene":"上课模式","log_ids":[3,4,5,6],"actions":4}}`。
- `POST /api/attendance/manual {"student_label":"演示样本-01"}`：建记录 id=2，source=manual；
  `GET /api/attendance?date=2026-12-01` 能查到。
- `PATCH /api/devices/6 {"state":"on"}`：灯光设备 state 变为 on。
- SQLite 种子计数：sys_user 3、classroom 1、device 10、schedule 11、control_rule 6、
  scene_mode 2；课表 2026-12-02：编译原理 08:00-09:40、微机原理 10:00-11:40、
  软件工程实验 14:00-15:40。

## 测试中发现的并行干扰（需总协调员注意）

测试窗口内（12:39）共享后端/数据库上出现了非本任务的操作：后端日志在冒烟测试
开始前已有他方请求的访问记录；验证阶段 `GET /api/rules` 出现第 7 条规则
“前端测试规则”，`attendance_record` 多出一条 12:39:19 的手动补签（id=1，非本任务所建），
疑似前端/网关端并行联调所致。本任务未删除这些记录（避免破坏他方测试），
但**联合演示前建议总协调员删库重建**：停后端后删 `platform/data/smart_classroom.db`
再启动，即恢复干净种子状态（6 条规则、0 条运行时记录）。

## 未覆盖

- 未做网关真实联调（网关端不在本任务范围内；MQTT 层面的收发均已用 paho 客户端模拟验证）。
- 未做 MySQL 8 切换实测（无 MySQL 环境；代码只依赖 DATABASE_URL，见 database.py 说明）。
- 未做长时间运行/断线重连实测（重连参数 reconnect_delay_set(1, 30) 已配置，
  broker_connected 标志在 health 中可读；建议联调时拔线验证一次）。
