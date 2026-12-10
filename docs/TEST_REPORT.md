# 实验四测试与本机验证记录

执行日期：2026-12-10。统一入口：`bash scripts/run_tests.sh`，结果文件 `tests/results/latest.json`。

## 自动化测试结果

| 套件 | 总数 | 通过 | 失败 | 错误 |
|---|---:|---:|---:|---:|
| 组件测试（基本路径法） | 60 | 60 | 0 | 0 |
| API 功能测试（等价类划分） | 42 | 42 | 0 | 0 |
| 合计 | 102 | 102 | 0 | 0 |

性能小测（隔离栈，临时 SQLite + 随机端口；门槛：错误率 0、p95 < 1000 ms）：

| 场景 | 样本 | 错误率 | p50 | p95 | 吞吐 |
|---|---:|---:|---:|---:|---:|
| 顺序混合读 | 200 | 0 | 2.72 ms | 3.64 ms | 371.0 rps |
| 并发读 8×25 | 200 | 0 | 28.72 ms | 41.35 ms | 254.7 rps |
| 登录 | 50 | 0 | 1.68 ms | 2.77 ms | 534.0 rps |
| 手动控制写（含 MQTT 发布） | 30 | 0 | 5.14 ms | 6.66 ms | 181.9 rps |

注：性能数字为本机隔离环境小样本结果，只证明原型量级下无明显瓶颈，不代表云端生产性能。

## 本机全链路验证（2026-12-10）

amqtt broker（18883）+ FastAPI 后端（临时 SQLite，8000）+ 网关 `co2-high` 场景 40 秒 + Vite 前端（5173）：

- `/api/health` 返回 broker_connected=true、db=ok。
- CO2 升至 1013 ppm 时规则 R1 触发，新风开启，告警 `co2_high`（warning）落库，控制日志 1 条（fresh_air / on / rule / done）。
- 教师端、学生端、管理员端页面均可打开，教师端可见 CO2 偏高提示、未确认告警与新风开启状态；学生端只读。
- 前端 `npm run build` 成功；原有 `gateway/test_rule_engine.py` 回归全部通过。

## 发现并修复的缺陷

1. 规则引擎空 conditions 无条件触发；2. self_check 负规则数时 ok 与 items 矛盾；
3. 伪造原型 token 不查库；4. PATCH 传 null 返回 500；5. 设备空字段可创建；
6. 规则空条件/动作、未知运算符、负 duration/grace 可创建；7. 手动控制未知设备/动作被接受；
8. 手动补签空标签/非法 result/越界 confidence 被接受；9. control logs 负 limit 返回全部；
10. 专注度模拟公式代码系数与实验三报告不一致（统一为 0.03）；11. 集成脚本 0 记录仍 exit 0（已加断言）；
12. 网关 MQTT 地址不可配置（已支持 MQTT_HOST/MQTT_PORT）；13. compose 硬编码口令（已外置到 .env）。

## 未验证项

- Azure 实机部署已完成（见文末记录）；HTTPS、真实传感器/考勤硬件未验证。
- 人脸考勤、专注度、传感器均为模拟；种子口令明文、token 原型级、无分页，生产化需另行改造。

## 扩充轮与三轮记录（2026-12-10）
- 方法 266（265 通过、1 短时 soak 跳过）、subTest 671、性能 480 样本。
- 新增：性质 27、API 矩阵 49/332 subTest、MQTT 集成 35/254 subTest、前端契约 25、部署静态 28。
- 缺陷累计 23 项（D01-D23），见 DEFECT_LOG.md。
- 轮次：round1-expanded、round2-defect-retest、final-acceptance，明细 tests/results/rounds.jsonl。
- 长稳：tests/soak_test.py 有效 >3 小时，结果见交付测试记录与报告第 4 章。
- 长稳实测：2026-12-10 11:17:33 至 14:29:17（北京时间），有效 11415.5 秒（3小时10分15秒）；12:53 VM 重启中断，12:53:57 断点续跑，停机不计有效时长。传感器 2294 条、补传 73 条、估算丢失 0、API 探活 2928 次错误 0、检查点 189、broker 断网注入 3 次共 362 秒、手动控制 18 次、告警 2 条、缓冲待补传 0，PASS。
- 三轮：round1-expanded 11:24 commit e22a3f5 40.78s；round2-defect-retest 11:26 commit 2238e59 44.53s；final-acceptance 14:32 commit 2238e59 49.62s；每轮 266 方法/265 通过/1 跳过/671 subTest/性能 PASS。

## Azure 实机部署验证（2026-12-10）
- 机器：Azure northcentralus，Standard_B2als_v2（2核4G），Ubuntu 24.04.5，公网 IP 130.131.42.229，FQDN smart-classroom-exp4-yzq.northcentralus.cloudapp.azure.com；Docker 29.1.3、Compose 2.40.3、MySQL 8.0.46、EMQX 5.8.6。未用 swap。
- 16:28（北京时间）开始 build/up；首次因 mysql:8.0.46 镜像无 healthcheck.sh 导致 MySQL unhealthy（D24），改 SELECT 1 健康检查后五服务全部 healthy。
- 公网与本机 `/` 均 200，`/api/health` 返回 db=ok、broker_connected=true；宿主机监听仅 22/80，外部节点探测 1883/3306/8000/5173 均超时不可达。
- MySQL 12 张表齐全，传感器分钟聚合持续入库；16:36:43 规则 R1 以 CO2=1070ppm 触发，co2_high 告警与控制日志各落库 1 条。
- 三角色登录均 200；teacher/student 写规则均 403。
- 网关先于 backend 触发告警会丢失（D25），已改 gateway 等 backend healthy 后启动。

## CO2 闭环缺陷复测（2026-12-10）
- D26：公网站点 CO2 约1522ppm、新风已 on 但不降，根因为 sensor_sim 未读取执行器状态。已改有状态模型并由 gateway/main 传入 devices snapshot；灯光/空调反馈一并闭环。
- 新增4项组件测试：新风开下降至1000以下、新风关上升、规则触发闭环、灯光/空调反馈。全量270方法（269通过、1短时soak跳过）、671 subTest、性能PASS。

## 传感器手动调节（2026-12-10）
- 教师/管理员大屏温度、湿度、光照、CO2、人数、烟雾卡片旁新增“调节”；输入后点“确定”，后端鉴权并落 control_log，经 classroom/101/sensor/override 下发网关 SensorSim，下一帧经规则引擎、MQTT 与入库链路响应。学生调用返回 403，非法范围返回 422。
- 新增11项测试（组件4、API3、前端契约4）；全量281方法（280通过、1短时soak跳过）、691 subTest、性能PASS。
- Azure实测：学生403、非法值422；CO2设1200ppm后新风on并产生co2_high告警，光照设200lux后灯on，温度设30℃后空调on；随后设回正常值并全部恢复自动，最终约24.0℃、693lux、786ppm、烟雾off，五服务healthy。
