# 智慧教室环境监控与自动控制平台（软件工程实验三原型）

选题：物联网边缘计算平台（第 7 题），场景：智慧教室，演示 1 间教室（101）。
架构：边缘设备层 / 网络通信层（MQTT）/ 平台服务层 / 应用层；核心模型“设备-数据-规则”。

## 界面预览
教师端授课大屏（讲台智慧屏幕）：环境状态、课堂控制、最新告警与今日考勤。

![教师端授课大屏](docs/images/teacher-board.png)

学生端实时看板：只读展示当前环境与设备状态。

![学生端实时看板](docs/images/student-board.png)

## 系统部署

Docker Compose 全栈部署（EMQX + MySQL 8 + 后端 + 网关 + 前端 nginx，只公开 80 端口）见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)；测试报告见 [docs/TEST_REPORT.md](docs/TEST_REPORT.md)。
![部署图](docs/images/deployment.png)

## 目录结构
- `gateway/` 网关端（Python）：传感器模拟、规则引擎、MQTT 客户端、本地缓冲与断网自治、课前准备调度、考勤模拟、专注度模拟、课前自检；`gateway/test_rule_engine.py` 为规则引擎回归测试（迟滞、容错、时间戳计时）
- `platform/` 平台后端（FastAPI + SQLAlchemy）：REST API、MQTT 订阅入库、规则配置、告警、考勤、专注度查询；`platform/smoke_test.py` 为后端冒烟测试
- `frontend/` 前端（Vite + Vue3 + ECharts）：监控大屏、设备管理、规则配置、告警、考勤
- `scripts/` 启动脚本与 amqtt broker；`CONTRACT.md` 三端接口契约；`docker-compose.yml`（EMQX+MySQL 8，有 Docker 的机器用）

## 快速启动（本机原型：amqtt + SQLite，无需 Docker/MySQL）
```bash
# 1. 创建虚拟环境并安装依赖（仓库内建 .venv；Windows 用 .venv\Scripts\pip）
python -m venv .venv
.venv/bin/pip install -r requirements.txt
# 2. 一键启动 broker + 后端 + 网关
bash scripts/start_all.sh
# 3. 前端（另开终端）
cd frontend && npm install && npm run dev
# 访问 http://127.0.0.1:5173 ，演示账号 admin/admin123（管理员）、teacher/teacher123（教师）、student/student123（学生）
# 停止：bash scripts/stop_all.sh
```
启动脚本的 Python 选择顺序：`PY` 环境变量 > 本仓库 `.venv` > 开发机 venv > 系统 python。
显式指定也行：`PY=.venv/bin/python bash scripts/start_all.sh`（Windows Git Bash 里是 `PY=.venv/Scripts/python.exe`）。

## 在自己电脑上跑（Windows / macOS）
1. 装好 Python 3.10+、Node.js 18+、Git（Windows 用 Git Bash 跑下面的命令）。
2. 解压代码，进目录：`python -m venv .venv`，再 `.venv/Scripts/pip install -r requirements.txt`（macOS/Linux 用 `.venv/bin/pip`）。
3. `bash scripts/start_all.sh`，另开终端 `cd frontend && npm install && npm run dev`，打开 http://127.0.0.1:5173。
4. 演示账号与上面相同。`SCENARIO=co2-high bash scripts/start_all.sh` 可演示规则触发。

## 演示规则触发
```bash
SCENARIO=co2-high bash scripts/start_all.sh   # CO2 冲高，触发 R1 开新风+告警
SCENARIO=light-low bash scripts/start_all.sh   # 光照拉低，触发 R2 开灯
```

教师/管理员登录大屏后，每个传感器卡片旁都有“调节”按钮：温度、湿度、光照、CO2、人数可输入数值点“确定”，也可一键设为越阈值；烟雾可直接触发/恢复。设定先经后端鉴权、落控制日志，再由 MQTT 下发到网关传感器模拟状态，下一帧读数经本地规则引擎、MQTT 上报和后端入库，因此能看到新风、灯光、空调等设备真实响应。学生只读，不显示调节按钮。点“恢复自动”或页眉“全部恢复自动”可结束手动设定。

## 测试
```bash
bash scripts/run_tests.sh                    # 实验四统一测试：281 方法 + 性能，结果写 tests/results/latest.json
.venv/bin/python gateway/test_rule_engine.py  # 规则引擎回归测试（迟滞、容错、时间戳计时、上升沿、热重载）
.venv/bin/python platform/smoke_test.py       # 后端冒烟测试（需 broker 与后端已启动）
bash scripts/integration_check.sh           # 整点联调：课前 20 分钟触发 + 考勤 30 秒一条（约 12 分钟，自动恢复课表）
```

## 已知行为（不是故障）
- CO₂ 为闭环模拟：新风关且上课有人时向 `700 + 人数×25` ppm 上升并触发 R1；新风开后向约 `650 + 人数×8` ppm 渐进下降，数分钟内可降到 1000ppm 以下。演示时可观察告警、新风开启与浓度回落的完整闭环。
- Python 建议用 3.12 或 3.13 正式版，不要用 3.13 RC 候选版。
- 日志编码随启动环境变化：用 `PYTHONIOENCODING=utf-8` 启动可固定 UTF-8；已经是 GBK 的日志用 `iconv -f GBK -t UTF-8 logs-gateway.txt | tail -n 30` 转码查看。
- 重启电脑/注销后服务要手动重起，没有开机自启；前端是 Vite dev server，仅供实验用，不适合对外提供服务。

## 故障排查
- 端口被占用（18883 / 8000 / 5173 之一报 address already in use）：先查谁占了端口，`ss -ltnp | grep -E '18883|8000|5173'`，再按 PID 停掉旧进程（`kill <PID>`），或先跑一遍 `bash scripts/stop_all.sh`（前端 vite 需手动停：`pkill -f "vite --host"`）。不要直接删库，端口问题与数据库无关。
- Broker 起不来：看 `logs-broker.txt` 最后一行；常见原因是 18883 已被旧 broker 占住（按上一条处理），或虚拟环境不对（必须用装了依赖的 Python：仓库 `.venv` 或 `PY` 指定的解释器，系统 python 一般没有 amqtt）。确认命令：`curl -s http://127.0.0.1:8000/api/health` 里的 `broker_connected` 应为 true；为 false 且 broker 日志正常时，多半是后端先于 broker 启动，等几秒让 paho 自动重连即可。
- 前端连不上后端（页面报“网络请求失败：后端未启动或不可达”）：先确认后端在跑，`curl -s http://127.0.0.1:8000/api/health` 应返回 `{"code":0,...}`；再确认前端走的是 vite 代理（`frontend/vite.config.js` 把 `/api` 代理到 8000），不要直接用浏览器打开 8000 的接口地址当页面用；若登录后接口报 401，先退出重登一次（token 存在 localStorage，换了数据库或重启后端后旧 token 会失效）。
- 规则改完网关没反应：改规则后后端会向 `classroom/101/rule/config` 发布全量规则并覆盖网关 `gateway/rules.json`，这是契约行为，不是 bug；网关日志出现“规则已更新：收到 rule/config，共 6 条”即表示同步成功。
- 想从干净状态重跑：停掉全部进程后删 `platform/data/smart_classroom.db` 与 `gateway/data/buffer.db`，再 `bash scripts/start_all.sh`，后端启动时自动建表并写入种子数据（6 条规则、10 台设备、3 个演示账号）。

## 借鉴与许可
见 docs/REFERENCES.md（GitHub 开源借鉴清单）与实验三报告参考文献。
