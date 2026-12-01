# GitHub 借鉴清单（实验三）

查阅时间：2026-12-01。以下仓库仅借鉴其公开文档中描述的架构思路与通用模式，
**未复制任何源代码**。查阅时各仓库未见明确的 LICENSE 文件声明，因此本项目不复用
其具体实现；如后续需复用具体代码，须先确认许可证。报告参考文献中同样注明。

## 1. Zeroair11/smartgrow-ai（智能温室，FastAPI + Vue 3）
- 地址：https://github.com/Zeroair11/smartgrow-ai
- 借鉴点：FastAPI 后端 + Vue 3 前端的分层结构；API 版本化（/api/v1）；SQLAlchemy ORM
  （SQLite / PostgreSQL 可切换）；自动化引擎与命令生命周期（Pending -> Acked -> Completed）；
  边缘端断网仍本地执行安全联锁的自治思想；管理端多模块划分（仪表盘、设备、规则、告警）。
- 用在本项目：平台后端分层与命令确认流程、网关断网自治的设计依据。

## 2. TunSopheak/Smart-Classroom-AI-IoT（智慧教室 AI 监控，FastAPI + SQLite）
- 地址：https://github.com/TunSopheak/Smart-Classroom-AI-IoT
- 借鉴点：FastAPI + SQLAlchemy + SQLite 的轻量 MVP 分层（设备层 / AI 层 / 后端层 /
  仪表盘层 / 数据层）；人脸考勤 + 手动/二维码备用签到（识别失败走人工补签）；
  演示账号约定（admin/admin123、teacher/teacher123）；明确声明“本地演示用 MVP，
  非生产部署”的诚实口径。
- 用在本项目：后端结构、考勤失败补签流程、原型定位的写法。

## 3. kchimbodza/iot-edge-device-simulation（IoT 边缘设备模拟，Python + MQTT）
- 地址：https://github.com/kchimbodza/iot-edge-device-simulation
- 借鉴点：Sense -> Send -> Act 循环结构；传感器读数转 JSON 经 MQTT 发布；
  执行器命令主题与执行结果回传；用模拟器代替真实硬件、在笔记本上完整跑通；
  APScheduler 定时采集；附带 122 个测试的测试意识。
- 用在本项目：网关端模块划分与模拟传感器方案、命令回传机制。

## 4. YIGOSA2/edge-ai-gateway（边缘 AI 网关，多传感器 + 本地 SQLite + MQTT 上报）
- 地址：https://github.com/YIGOSA2/edge-ai-gateway
- 借鉴点：边缘端多传感器采集、本地 SQLite 存储、MQTT 云端上报、实时 Web 仪表盘
  的组合形态。
- 用在本项目：网关本地缓冲 + 上报的整体形态参考。

## 5. rikp414/iiot-telemetry-platform（工业物联网遥测，MQTT -> FastAPI -> SQLite -> 仪表盘）
- 地址：https://github.com/rikp414/iiot-telemetry-platform
- 借鉴点（仅仓库描述）：MQTT 接收未知结构遥测、扁平化处理、存 SQLite、FastAPI
  提供实时监控仪表盘的数据管道形态。
- 用在本项目：平台侧“订阅-处理-入库-展示”管道形态参考。

## 6. singwangho/etig-example（EMQX + Telegraf + InfluxDB + Grafana 演示栈）
- 地址：https://github.com/singwangho/etig-example
- 借鉴点：以 EMQX 为核心的演示栈做法，以及 Python 编写的 mqtt-tester 演示程序思路。
- 用在本项目：docker-compose.yml 中 EMQX 服务的选型依据（实验四部署用）。

## 7. randomstring/MQTTsensord（Python MQTT 传感器网关）
- 地址：https://github.com/randomstring/MQTTsensord
- 借鉴点：以 MQTT 客户端/网关承载多个传感器与服务的组织方式。
- 用在本项目：网关多传感器统一接入的组织思路参考。
