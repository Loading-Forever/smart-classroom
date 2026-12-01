# 智慧教室环境监控与自动控制平台（软件工程实验三原型）

选题：物联网边缘计算平台（第 7 题），场景：智慧教室，演示 1 间教室（101）。
架构：边缘设备层 / 网络通信层（MQTT）/ 平台服务层 / 应用层；核心模型“设备-数据-规则”。

## 目录结构
- `gateway/` 网关端（Python）：传感器模拟、规则引擎、MQTT 客户端、本地缓冲与断网自治、课前准备调度
- `platform/` 平台后端（FastAPI + SQLAlchemy）：REST API、MQTT 订阅入库、规则配置、告警、考勤
- `frontend/` 前端（Vite + Vue3 + ECharts）：监控大屏、设备管理、规则配置、告警、考勤
- `scripts/` 启动脚本与 amqtt broker；`CONTRACT.md` 三端接口契约；`docker-compose.yml`（EMQX+MySQL 8，有 Docker 的机器用）

## 快速启动（本机原型：amqtt + SQLite，无需 Docker/MySQL）
```bash
# 1. 创建虚拟环境并安装依赖
python3 -m venv ~/workspace/.venvs/smart-classroom
~/workspace/.venvs/smart-classroom/bin/pip install -r requirements.txt
# 2. 一键启动 broker + 后端 + 网关
bash scripts/start_all.sh
# 3. 前端（另开终端）
cd frontend && npm install && npm run dev
# 访问 http://127.0.0.1:5173 ，演示账号 admin/admin123（管理员）、teacher/teacher123（教师）、student/student123（学生）
# 停止：bash scripts/stop_all.sh
```

## 演示规则触发
```bash
SCENARIO=co2-high bash scripts/start_all.sh   # CO2 冲高，触发 R1 开新风+告警
SCENARIO=light-low bash scripts/start_all.sh   # 光照拉低，触发 R2 开灯
```

## 借鉴与许可
见 docs/REFERENCES.md（GitHub 开源借鉴清单）与实验三报告参考文献。
