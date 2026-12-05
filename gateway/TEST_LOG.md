# 网关端测试日志

测试时间：2026-12-01 12:37–12:54（北京时间）。测试人：网关端开发（子代理）。
环境：Python `~/workspace/.venvs/smart-classroom/bin/python`（paho-mqtt 2.2.0、
amqtt 0.12.2、SQLAlchemy 2.1.9）；Broker：`scripts/run_broker.py`
（amqtt，127.0.0.1:18883，匿名）。订阅验证用自写小脚本
（paho 订阅 `classroom/101/#`，日志在 /tmp/gwtest/，非仓库文件）。
注意：测试期间共享 broker（127.0.0.1:18883）上已有平台后端与前端在跑；
按总协调员要求，未调用共享后端的任何增删改接口，规则同步测试改用
paho 自发 `classroom/101/rule/config` 验证。

## 0. 单元自检（实测前，全部通过）

```
rule_engine: R1 上升沿/R5 duration/R6 均通过
device_control: 通过，ac 状态 {'state': 'on', 'mode': 'cool', 'temperature': 24}
co2-high 13 条 CO2: [747, 791, 819, 886, 954, 1026, 1087, 1150, 1169, 1184, 1218, 1298, 1298] -> 末值应>1000: True
light-low: [213, 153, 242]
smoke 场景 1-8 条 smoke: [False, False, True, True, True, True, False, False]
empty 人数: [0, 0, 0]
pre_scheduler: 通过，PREP_ACTIONS= 4 条
face_match: 200 条中 {'failed': 10, 'matched': 190} 样本: ['演示样本-01'..'演示样本-05'] confidence 范围: 0.85 0.98
ALL UNIT CHECKS PASSED
```

- R1：CO2=1100 触发一次、重复评估不触发、条件解除后可再触发。
- R5：RULE_TIME_SCALE=60 演示加速下，occupancy=0 持续 10 秒（折算 600 秒）触发。
- pre_scheduler：课 08:00、PREP=20 分钟，07:45 到点一次、同课不重复。
- face_match：200 次模拟中 failed 10 次（约 5%），confidence 均在 0.85~0.98。
- 热重载状态保留（Gemini 审查后修复，见 §6）：触发 → reload → 不重复触发 → 解除 → 可再触发，通过。

## 1. 常态运行 60 秒（T1）—— 通过

命令：`python -m gateway.main --scenario normal --duration 60`（broker 另开终端在跑）。
订阅端共收到 sensor/data **13 条**（含启动时 1 条补传，见下），无规则触发，
执行器全程保持 off。

订阅端前 3 条（原文）：

```
12:40:04 classroom/101/sensor/data {"room": "101", "ts": "2026-12-01T12:39:59", "temperature": 22.0, "humidity": 45.9, "light": 511, "co2": 790, "occupancy": 3, "smoke": false, "replayed": true}
12:40:05 classroom/101/sensor/data {"room": "101", "ts": "2026-12-01T12:40:05", "temperature": 21.9, "humidity": 45.5, "light": 466, "co2": 734, "occupancy": 2, "smoke": false, "replayed": false}
12:40:09 classroom/101/sensor/data {"room": "101", "ts": "2026-12-01T12:40:09", "temperature": 21.9, "humidity": 44.9, "light": 487, "co2": 728, "occupancy": 1, "smoke": false, "replayed": false}
```

网关日志关键行（原文）：

```
2026-12-01 12:39:59 [WARNING] gateway.main: 离线运行中，已缓冲 0 条；采集与规则引擎继续本地运行
2026-12-01 12:39:59 [WARNING] gateway.main: 传感器数据发布失败，已写入本地缓冲（id=1，共 1 条）
2026-12-01 12:40:00 [INFO] gateway.mqtt: MQTT 已连接 127.0.0.1:18883
2026-12-01 12:40:04 [INFO] gateway.main: MQTT 重连成功，开始补传缓冲数据（共 1 条）
2026-12-01 12:40:05 [INFO] gateway.main: 断网补传完成：已补传 1 条（replayed=true），剩余缓冲 0 条
2026-12-01 12:40:59 [INFO] gateway.main: 达到设定运行时长 60.0 秒，正常退出
```

说明：首 tick 发生在 MQTT 连接建立之前（connect_async 异步），该条数据
先进缓冲、连接成功后以 replayed=true 补传。此竞态在 T3 复现并修复（见 §6）；
T1 的 13 条中有 12 条实时 + 1 条补传，数据无丢失。

## 2. SCENARIO=co2-high（T2）—— 通过，R1 触发

命令：`SCENARIO=co2-high python -m gateway.main --duration 80`。
CO2 序列（订阅端）：757 809 825 892 952 962 **1008** 1133 1133 1222 1168 1237
1289 1260 1208 1301 1244（约 60 秒爬升到 1100~1300，符合设计）。

网关日志（原文）：

```
2026-12-01 12:41:55 [INFO] gateway.rules: 规则触发 R1 CO2超标开新风（value=1008）
2026-12-01 12:41:55 [INFO] gateway.main: 执行动作 source=rule rule=1 fresh_air on -> 成功
2026-12-01 12:41:55 [INFO] gateway.main: 告警已发布：{'level': 'warning', 'type': 'co2_high', 'message': 'CO2 浓度 1008ppm 超过 1000ppm 阈值', 'value': 1008, 'ts': '2026-12-01T12:41:55'}
```

订阅端（原文）：

```
12:41:55 classroom/101/control/result {"device": "fresh_air", "action": "on", "success": true, "source": "rule", "rule_id": 1, "ts": "2026-12-01T12:41:55"}
12:41:55 classroom/101/alarm {"level": "warning", "type": "co2_high", "message": "CO2 浓度 1008ppm 超过 1000ppm 阈值", "value": 1008, "ts": "2026-12-01T12:41:55"}
```

退出时执行器状态：fresh_air on，其余 off。R1 在 80 秒内只触发一次（上升沿有效，
CO2 此后持续 >1000 未重复触发）。

## 3. SCENARIO=light-low（T3）—— 通过，R2 触发（附一次失败重跑）

首次运行（T3）：光照 175lux 时 R2 触发、灯 on，但 control/result 未到达
订阅端。原因见 §6 首 tick 竞态：R2 在第 1 tick（MQTT 尚未连接）即触发，
control/result 发布失败（网关日志有明确 warning），传感器数据先进缓冲后补传。
本地执行本身成功（light on、control_log 已记），丢的只是该条 MQTT 结果发布。

修复后重跑（T3b，`--duration 30`），网关日志（原文）：

```
2026-12-01 12:44:09 [INFO] gateway.main: MQTT 初始连接已建立，开始采集
2026-12-01 12:44:09 [INFO] gateway.rules: 规则触发 R2 光照不足开灯（value=229）
2026-12-01 12:44:09 [INFO] gateway.main: 执行动作 source=rule rule=2 light on -> 成功
```

订阅端（原文）：

```
12:44:09 classroom/101/control/result {"device": "light", "action": "on", "success": true, "source": "rule", "rule_id": 2, "ts": "2026-12-01T12:44:09"}
```

光照序列：229 180 197 244 190 226 176（均 <300lux，符合 150~250 设计）。
退出时 light on，其余 off。

## 4. 断网自治实测（T4，核心验收项）—— 通过（跑了三遍，第三遍拿到订阅端证据）

### T4（第一遍，SCENARIO=co2-high，--duration 120）

- 12:47:06 网关启动；12:47:07 连接成功，前 3 条实时发布（CO2 739/795/855）。
- 12:47:21 kill 掉 broker（共享 broker 进程，见 §6 说明），网关日志：

```
2026-12-01 12:47:21 [WARNING] gateway.mqtt: MQTT 断开连接 reason_code=Unspecified error，本地采集与规则引擎继续运行，将自动重连（指数退避 1~30 秒）
2026-12-01 12:47:22 [WARNING] gateway.main: 离线运行中，已缓冲 0 条；采集与规则引擎继续本地运行
2026-12-01 12:47:22 [WARNING] gateway.main: 传感器数据发布失败，已写入本地缓冲（id=1，共 1 条）
2026-12-01 12:47:27 [WARNING] gateway.main: 传感器数据发布失败，已写入本地缓冲（id=2，共 2 条）
2026-12-01 12:47:32 [WARNING] gateway.main: 传感器数据发布失败，已写入本地缓冲（id=3，共 3 条）
2026-12-01 12:47:37 [INFO] gateway.rules: 规则触发 R1 CO2超标开新风（value=1015）
2026-12-01 12:47:37 [INFO] gateway.main: 执行动作 source=rule rule=1 fresh_air on -> 成功
2026-12-01 12:47:37 [WARNING] gateway.main: control/result 发送失败（离线）：{'device': 'fresh_air', 'action': 'on', 'success': True, 'source': 'rule', 'rule_id': 1, 'ts': '2026-12-01T12:47:37'}
2026-12-01 12:47:37 [WARNING] gateway.main: 告警发送失败（离线）：{'level': 'warning', 'type': 'co2_high', 'message': 'CO2 浓度 1015ppm 超过 1000ppm 阈值', 'value': 1015, 'ts': '2026-12-01T12:47:37'}
2026-12-01 12:47:52 [WARNING] gateway.main: 离线运行中，已缓冲 6 条；采集与规则引擎继续本地运行
```

  离线期间 R1 在本地正常触发（新风 on），执行记录写入 control_log，
  control/result 与 alarm 因断网发不出去（仅记本地日志，见 §7 已知问题）。
  离线期 buffer.db 查询：`buffered: 6`，
  `control_log: [('rule', 1, 'fresh_air', 'on', 1)]`。
- 12:47:54 重启 broker；12:48:22 网关自动重连：

```
2026-12-01 12:48:22 [INFO] gateway.main: MQTT 重连成功，开始补传缓冲数据（共 12 条）
2026-12-01 12:48:22 [INFO] gateway.main: 断网补传完成：已补传 12 条（replayed=true），剩余缓冲 0 条
```

  buffer.db 查询：`buffered: 0`。网关 12:49:07 正常退出，终态 fresh_air on。
- 不足：订阅端在 broker 断线后按自身退避重连，12:48:27 才重新连上，
  错过了 12:48:22 的补传突发，未能在订阅端直接看到 replayed 消息。
  故补跑 T4b/T4c（见下）。

### T4b（第二遍，normal，--duration 110）

离线缓冲 1→5 条增长正常；重启 broker 后网关 12:50:20 重连，
补传 6 条、缓冲清零（网关日志与 buffer.db 查询一致）。
但新开的见证订阅者因测试脚本 bug（`loop_forever()` 在 broker 刚重启、
端口未监听时首次重连抛 ConnectionRefusedError 直接崩溃）未能连上，
仍未拿到订阅端证据。已修复订阅脚本（改用 loop_start + connect_async，
后台线程退避重试）。

### T4c（第三遍，normal，--duration 100）—— 订阅端证据完整

- 12:51:49 kill broker；离线期缓冲增长到 6 条（中途查询），“离线运行中”
  日志按 30 秒间隔打印。
- 12:52:20 重启 broker 并立即启动修复后的见证订阅者；12:52:50 网关重连：

```
2026-12-01 12:52:54 [INFO] gateway.main: MQTT 重连成功，开始补传缓冲数据（共 12 条）
2026-12-01 12:52:54 [INFO] gateway.main: 断网补传完成：已补传 12 条（replayed=true），剩余缓冲 0 条
```

- 见证订阅端在 12:52:54 同一秒收到 **12 条 replayed=true 消息**，ts 按
  时间顺序 12:51:54 → 12:52:49（5 秒间隔，无乱序、无丢失）：

```
12:52:54 classroom/101/sensor/data {"room": "101", "ts": "2026-12-01T12:51:54", "temperature": 22.0, "humidity": 44.4, "light": 554, "co2": 835, "occupancy": 5, "smoke": false, "replayed": true}
12:52:54 classroom/101/sensor/data {"room": "101", "ts": "2026-12-01T12:51:59", "temperature": 21.9, "humidity": 43.8, "light": 558, "co2": 836, "occupancy": 5, "smoke": false, "replayed": true}
12:52:54 classroom/101/sensor/data {"room": "101", "ts": "2026-12-01T12:52:04", "temperature": 22.0, "humidity": 44.4, "light": 421, "co2": 802, "occupancy": 4, "smoke": false, "replayed": true}
…（中间 7 条略，ts 依次为 12:52:09 / 12:52:14 / 12:52:19 / 12:52:24 / 12:52:29 / 12:52:34 / 12:52:39，均为 replayed=true）
12:52:54 classroom/101/sensor/data {"room": "101", "ts": "2026-12-01T12:52:44", "temperature": 22.0, "humidity": 44.4, "light": 521, "co2": 772, "occupancy": 3, "smoke": false, "replayed": true}
12:52:54 classroom/101/sensor/data {"room": "101", "ts": "2026-12-01T12:52:49", "temperature": 22.1, "humidity": 45.2, "light": 536, "co2": 782, "occupancy": 4, "smoke": false, "replayed": true}
```

- 补传后 buffer.db 查询：`buffered: 0`。网关 12:53:19 正常退出。

## 5. 附加验证（均通过）

### 5.1 规则同步 rule/config（paho 自发，未调后端接口）

网关运行中（normal，--duration 50），用 paho 发布 rule/config
（把 R2 阈值从 300 改为 100，其余 5 条不变）。网关日志：

```
2026-12-01 12:45:11 [INFO] gateway.main: 规则已更新：收到 rule/config，共 6 条，已覆盖 rules.json
```

发布后查 rules.json：R2 条件变为 `light < 100`。验证完已恢复种子版
rules.json（R2=300）。注意：平台后端也会下发 retained rule/config，
每次网关重连订阅后都会收到并覆盖 rules.json（T4 重连时即发生一次，
当时收到的是平台版 6 条规则）；这是契约规定的行为，网关对此做了两处
兼容（见 §6），测试后均已把 rules.json 恢复为种子版。

### 5.2 手动控制 control/cmd（paho 自发）

```
发布：{"device": "curtain", "action": "on", "params": {}, "source": "manual", "rule_id": null, ...}
网关：2026-12-01 12:45:16 [INFO] gateway.main: 收到手动控制命令：curtain on {}
      2026-12-01 12:45:16 [INFO] gateway.main: 执行动作 source=manual rule=None curtain on -> 成功
订阅端：12:45:16 classroom/101/control/result {"device": "curtain", "action": "on", "success": true, "source": "manual", "rule_id": null, "ts": "2026-12-01T12:45:16"}
```

### 5.3 人脸考勤 --once

```
$ python -m gateway.face_match --once
考勤事件：{'student_label': '演示样本-02', 'result': 'matched', 'confidence': 0.86, 'ts': '2026-12-01T12:45:22'} 发布=成功
订阅端：12:45:22 classroom/101/attendance {"student_label": "演示样本-02", "result": "matched", "confidence": 0.86, "ts": "2026-12-01T12:45:22"}
```

### 5.4 SCENARIO=smoke（R6，--duration 30）

烟雾序列：false false **true true true true** false（持续 20 秒，符合设计）。
网关日志：

```
2026-12-01 12:53:55 [INFO] gateway.rules: 规则触发 R6 烟雾检出最高级告警（value=True）
2026-12-01 12:53:55 [INFO] gateway.main: 执行动作 source=rule rule=6 fresh_air on -> 成功
2026-12-01 12:53:55 [INFO] gateway.main: 告警已发布：{'level': 'critical', 'type': 'smoke', 'message': '教室 101 检测到烟雾，请立即处理', 'value': True, 'ts': '2026-12-01T12:53:55'}
```

订阅端：

```
12:53:55 classroom/101/control/result {"device": "fresh_air", "action": "on", "success": true, "source": "rule", "rule_id": 6, "ts": "2026-12-01T12:53:55"}
12:53:55 classroom/101/alarm {"level": "critical", "type": "smoke", "message": "教室 101 检测到烟雾，请立即处理", "value": true, "ts": "2026-12-01T12:53:55"}
```

### 5.5 课前准备调度器（单元级验证，未做整点联调）

`pre_scheduler.check_due`：课 2026-12-02 08:00《编译原理》、PREP=20，
07:45 判定到点一次、同课不重复。未做真实整点联调的原因：课表最近的课
在 12-02 08:00，测试时段（12-01 中午）无到点的课；演示加速
（PREP_DEMO_MINUTES=1）只改提前量、不改课表时间，同样需等到课前
1 分钟。主循环已接入（每 tick 检查一次）。

## 6. 测试中发现并修复的问题

1. **首 tick 竞态（T1/T3 发现，已修复）**：`connect_async` 是异步的，
   网关启动后立即采第一条数据时 MQTT 尚未连接，首条规则触发的
   control/result 发不出去（T3 的 R2），传感器数据则进缓冲后补传。
   修复：`main.py` 启动后先等 MQTT 连接（最多 10 秒），超时则进入
   离线运行；重跑 T3b 通过。
2. **热重载清空规则状态（Gemini 审查发现，已修复）**：`RuleEngine.load()`
   原先清空 `_satisfied_since` / `_triggered`，平台下发全量 rule/config
   后已触发规则会重复触发。修复：保留仍在新规则集里的 rule_id 的状态；
   T4 重连时平台 retained rule/config 下发导致重载，CO2 持续 >1000
   的情况下 R1 未重复触发，修复生效。
3. **平台版规则无 alarm 字段（联调发现，已兼容）**：CONTRACT 第 3 节的
   规则结构本身不含 alarm，平台下发的规则也没有 alarm 字段；若直接沿用，
   平台覆盖 rules.json 后 R1/R5/R6 将不再发告警。修复：rule_engine 增加
   `DEFAULT_ALARMS`（按 rule_id 映射：1→warning/co2_high、
   5→info/empty、6→critical/smoke），规则自带 alarm 优先，无 alarm
   字段时用默认映射。
4. **平台版 R3/R4 用 set 动作（联调发现，已兼容）**：平台规则里空调
   動作用的是 `set`（`{"mode":"cool","temperature":24}`），原先
   device_control 的 set 只改目标值不开机，会被理解为“没执行”。
   修复：set 同时把设备置为 on（设定目标值即投入运行），并在注释中说明。
5. **测试脚本问题（非网关代码）**：
   - `pkill -f sub.py` / `pgrep -f sub.py` 会匹配到自己 shell 的命令行
     （命令串里含有该字面量），两次把自己的 exec shell 杀掉；后改用
     “另起订阅者写新日志文件、不 kill 旧订阅者”和按 PID 杀进程规避。
   - 订阅脚本 `loop_forever()` 在 broker 刚重启、端口未监听时首次重连
     抛 ConnectionRefusedError 直接崩溃（T4b 见证失败的原因）；已改为
     loop_start + connect_async。
6. **共享 broker 说明**：测试用的 broker（127.0.0.1:18883）是另一端代理
   12:38 启动的共享 broker（PID 9186，另有平台后端 :8000 与前端 :5173
   在跑）。T4/T4b/T4c 按任务要求 kill broker 时，第一次 pgrep 命中了其
   父级 bash 包装进程（PID 9185），连带 broker 一起停掉；后两次直接
   kill python 进程（10613、10915）。每次 kill 后均由我重新启动 broker
   （broker2/3/4.log），测试结束时 broker 处于运行状态，未遗留停机。
   平台后端在断网期间也会断线，其重连行为不在网关端测试范围内。

## 7. 已知问题（2026-12-01 优化后更新）

1. ~~离线期触发的 control/result 与 alarm 不补发~~ **已修复（2026-12-01 优化）**：告警发布失败后写入网关本地 `buffered_alarms` 表，重连后按时间顺序补发（带 `replayed=true` 标记），补发成功后删除。`control/result` 仍只记网关本地日志（契约只要求传感器数据与告警补传）。实测（2026-12-01 13:34–13:35，alarm_replay_test.sh，日志在 ~/workspace/.build/logs/alarm_replay.log）：co2-high 场景断网触发 R1（13:34:42，CO2 1046ppm），告警进缓冲 1 条；重启 broker 后 13:35:12 重连，传感器补传 11 条、告警补发 1 条（replayed=true），缓冲清零，后端 alarm_record 新增 co2_high 行（13:34:43）。第一次尝试（13:32:50，CO2 1056ppm）的告警也在服务重启后的恢复启动中被补发入库，id=1。
2. ~~阈值抖动无防抖~~ **已修复（2026-12-01 优化）**：规则引擎加迟滞与容错。迟滞写在条件里（R1 50ppm、R2 50lux、R3/R4 1℃）：已触发的规则只有数值回到复位阈值另一侧才复位；容错写在规则里（R5 grace_ticks=2）：持续计时中允许连续 2 条读数不满足而不归零计时。迟滞口径已写入 CONTRACT.md 第 3 节；回归测试 `gateway/test_rule_engine.py` 6 项全部通过。
3. ~~duration 计时用网关处理时钟~~ **已修复（2026-12-01 优化）**：duration 计时改用数据自带时间戳（sensor/data 的 `ts` 字段，epoch 秒），主循环把读数时间戳传给 `evaluate(now=...)`；回归测试用 30 秒数据间隔验证触发。
4. **rules.json 会被平台 retained rule/config 覆盖**：每次网关重连订阅后，broker 会投递平台下发的 retained 全量规则并覆盖本地 rules.json。这是契约规定的行为；网关侧已做兼容（默认告警映射、重载状态保留）。交付时 rules.json 已恢复为 6 条种子规则版。
5. ~~pre_scheduler 与 face_match 的整点联调未做~~ **已补（2026-12-01 优化）**：脚本化整点联调 `~/workspace/.build/integration_run2.sh`：S1 用生产默认值 PREP=20 分钟验证课前 20 分钟触发（含课前自检）；S2 用演示加速验证考勤窗口 5 分钟、每 30 秒 1 条。结果见优化清单。
6. **告警确认后界面不刷新（优化期新发现，已修复）**：前端 `Alarms.vue` 的 `isAcked` 只认 `acked` 字段，API 返回的是 `ack` 字段，确认成功后界面仍显示“未确认”和确认按钮。修法：`isAcked` 补上 `a.ack === true` 判定。验证（2026-12-01 13:37–13:38）：先用 API 确认 13:34:43 的告警，再在浏览器上点掉 13:32:50 的告警，两条最终都显示已确认、确认按钮消失；截图 11-alarms-acked.png、12-alarms-all-acked.png。
7. **最终干净回归（2026-12-01 13:41–13:45）**：停全部进程、删两个库、`bash scripts/start_all.sh` + 前端从头启动。health ok（broker_connected true）；teacher 登录成功；/api/sensor/latest 有分钟聚合数据（13:42 分钟桶，温度均值 22.06℃、CO2 806.9ppm）；设备 10 条；规则 6 条（R1–R4 迟滞 50/50/1/1、R5 grace=2）；前端 200；`gateway/test_rule_engine.py` 6 项通过。`platform/smoke_test.py`（须在 platform/ 目录下跑）第一次跑 16/18：第 3 项的 2 个断言失败，原因是测试往 101 房发数、网关同时往同一分钟桶写数，样本数被污染（不是产品问题，是测试设计问题）；修法：后端传感器订阅改通配 `classroom/+/sensor/data` 并补 `_topic_match` 主题匹配，测试改用隔离房间 102；重跑 18/18 全部通过。注意：第一次修只改了订阅没改消息路由（`_HANDLERS.get(msg.topic)` 精确匹配把 102 消息丢了），4 项全失败，补了主题匹配才通过——改动要连路由一起改。

## 7. 时区修复验证（2026-12-05，Morais）
- 根因：网关用 naive datetime.now()，VM 系统时区 Etc/UTC，课表按北京时间写 → 12-05 07:40 准备、08:00 考勤均未触发（按 UTC 要到 15:40/16:00）。
- 修复：新增 gateway/beijing_time.py 与 platform/app/beijing_time.py（ZoneInfo Asia/Shanghai，缺 tzdata 时回落固定 +8）；网关（传感器/考勤/专注度/主循环/自检）与后端（MQTT 入库、手动控制/补签/确认/情景的时间戳、设备 updated_at）业务时间一律走 now_beijing()；integration_check.sh 临时课与 TODAY 也按北京时间算；CONTRACT.md 写明时间口径。数据库 created_at 仍为 SQLite func.now()（UTC），仅作审计列。
- 单元核查（2026-12-05 19:00）：now_beijing() 与 UTC 相差恰好 8 小时；check_due 在北京时间 07:40 返回 08:00 编译原理课，同一时刻按 UTC 时钟（前一日 23:40）返回空——复现并修复了失败场景；传感器 ts 为北京时间；规则引擎回归 6/6 通过。
