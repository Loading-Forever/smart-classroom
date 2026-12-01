# AI 使用记录（网关端）

用途限于代码骨架与交叉复查（second-opinion）。未外传任何身份、账号、
密码、密钥（本任务不涉及这些）。所用提示词与回答均不含项目外的敏感信息。

## 1. DeepSeek（deepseek-chat）—— 模块划分与 paho 踩坑建议
- 时间：2026-12-01 12:37（任务开始时）。
- 提示词大意：智慧教室网关原型，paho-mqtt 2.2.0 连 amqtt broker
  （127.0.0.1:18883），传感器每 5 秒发 JSON，规则引擎读 rules.json 做
  上升沿触发，断网时 SQLite 缓冲、重连后按序补传 replayed=true；请给
  模块划分建议并指出 paho 2.x 断线重连与 amqtt 兼容最易踩的坑。
- 调用插曲：首次调用失败，`ModuleNotFoundError: No module named
  'dynamic_credentials'`——脚本内 sys.path 指向了不存在的
  `templates/skill/bin`。当时用 `PYTHONPATH=/opt/muse/skills/
  custom-connector-setup/bin` 绕过后调用成功；后总协调员已修复脚本
  路径（改成正确的 `/opt/muse/skills/custom-connector-setup/bin`）。
- 采纳：
  - 模块划分（mqtt_client / local_store / rule_engine / device_control /
    main 的职责切分）按建议落地。
  - on_connect 里重新订阅（paho 2.x 重连后订阅不自动恢复）。
  - 显式 `protocol=MQTTv311, clean_session=True`（amqtt 对 v5 支持不完整）。
  - 补传时用 `wait_for_publish()` 确认，避免“假成功”导致缓冲被误标已补传。
- 未采纳（经核实为错误建议）：DeepSeek 称“用 loop_start() 时断线不会
  自动重连，需在 on_disconnect 里手动 reconnect()”。实测与 paho 文档
  行为不符——loop_start 后台线程会自动按 reconnect_delay_set 重连，
  本次断网测试（T4/T4b/T4c）三次均为自动重连成功，未做手动 reconnect。

## 2. Gemini —— 规则引擎 second-opinion（代码审查）
- 时间：2026-12-01 12:46（规则引擎写完、实测 T1/T2/T3 后）。
- 提示词大意：审查规则引擎核心逻辑（上升沿触发、duration_s 计时从条件
  首次持续满足开始算、条件解除复位、time.monotonic() 计时），指出逻辑
  漏洞与改进建议。
- 审查结论（3 点）与处理：
  1. **热重载状态丢失**：规则重载会清空 `_satisfied_since` /
     `_triggered`，导致已触发规则在重载后重复触发。**已采纳并修复**：
     `RuleEngine.load()` 改为保留仍在新规则集里的 rule_id 的状态；
     单元测试验证“触发 → reload → 不再重复触发 → 条件解除 → 可再触发”
     通过。实测 T4 重连时平台 retained rule/config 下发导致重载，
     CO2 持续 >1000 的情况下 R1 未重复触发，修复生效。
  2. **临界抖动（flapping）**：单次不满足立即复位，阈值边缘毛刺会让
     长 duration 规则难以达成。**未改**：任务契约明确要求“条件解除后
     复位”，防抖/迟滞与契约行为冲突；记入已知问题，作为后续改进项。
  3. **处理时间 vs 事件时间**：duration 计时用网关处理时钟，若传感器
     丢包/积压会失真。**未改**：本原型传感器为网关本地模拟、无网络
     延迟，monotonic 计时正确；记入已知问题。

## 3. GitHub 借鉴（只借鉴思路，未复制代码）
见 docs/REFERENCES.md。网关端实际用到的思路：
- kchimbodza/iot-edge-device-simulation：Sense → Send → Act 循环、
  传感器读数转 JSON 经 MQTT 发布、执行器命令主题与执行结果回传、
  用模拟器代替真实硬件。对应：sensor_sim.py → mqtt_client.py →
  rule_engine.py → device_control.py 的主循环结构。
- YIGOSA2/edge-ai-gateway：多传感器采集 + 本地 SQLite 存储 + MQTT
  云端上报的组合形态。对应：local_store.py（buffered_readings）+
  重连后按序补传。
- Zeroair11/smartgrow-ai：边缘断网仍本地执行安全联锁的自治思想。
  对应：断网自治——MQTT 断线时采集与规则引擎继续本地跑（T4 实测）。
