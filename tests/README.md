# 实验四自动化测试

统一入口（仓库根目录执行，含组件/性质/API/矩阵/MQTT集成/前端/部署静态/性能）：

```bash
bash scripts/run_tests.sh
```

- 解释器：优先 `$PYTHON`，否则 `~/workspace/.venvs/smart-classroom/bin/python`，再否则 `python3`。
- 结果：控制台汇总 + `tests/results/latest.json`（计数、性能分位、已知缺陷清单）；失败/错误/意外通过/性能不达标时退出码非 0。
- 隔离：临时目录 SQLite（`DATABASE_URL` 指向临时文件）、127.0.0.1 随机端口的 uvicorn 与 amqtt broker；不碰 `platform/data`、`gateway/data`，不占 8000/18883，跑完删临时目录。venv 无 httpx/pytest，故 API 测试用标准库 urllib 打真实 HTTP（不用 TestClient），组件测试用标准库 unittest。

## 覆盖

| 文件 | 内容 |
|---|---|
| `test_components.py` | 规则引擎（禁用、缺失指标、未知运算符、六种运算符阈值边界、AND、上升沿/复位、迟滞带及边界、duration 边界/打断/time_scale、grace 容错与超限、热重载保留触发/计时/新阈值/删规则、默认与自定义告警）、`local_store`（缓冲顺序/limit、补传标记删除、告警缓冲与读数缓冲隔离、control_log、持久化、并发写）、`pre_scheduler`（窗口边界、防重复、畸形课表、env）、`self_check`（四项检查与新鲜度）、`focus_sim`（系数 0.03：1 次变化 0.97、5 次 0.85、11 次上限 0.67、窗口清空）、`face_match`（事件字段/失败分支、5 分钟窗口与 30 秒节流）、`device_control`、`sensor_sim` |
| `test_api.py` | 登录成功（三角色）/错密/空值/大小写/缺字段/null/坏 JSON/注入式与超长输入、未授权与伪造 token、学生只读与写 403、教师不可管设备/规则、设备与规则 CRUD 及 400/404/422 边界、告警筛选/确认/幂等、手动补签与日期筛选、手动控制与日志、情景列表/应用、传感器/专注度/人数空态与 minutes 边界、health |
| `perf_test.py` | 顺序混合读 200、并发读 8×25、登录 50、手控写（含 MQTT 发布）30；输出样本量、错误率、mean/p50/p95/p99/max、吞吐；门槛：错误率 0 且 p95 < 1000ms |

## 缺陷与回归（2026-12-10 已修复）

下列 9 类缺陷在实验四测试中被发现并已修复，相关用例转为普通回归断言（102 项全绿）：

1. 规则引擎 `conditions=[]` 时无条件触发（`all([])=True`）。
2. `self_check` 在 `rules_count<0` 时 `items.rules_loaded=False` 但 `ok=True`，自相矛盾。
3. 原型 token 只解析不验签/不查库：伪造 `demo-admin-*` 可直接读写（`platform/app/auth.py` 已声明原型级、生产须改 JWT）。
4. `PATCH /api/devices/{id}` 传 `{"name": null}`、`PATCH /api/rules/{id}` 传 `{"enabled": null}` 返回 500（非信封格式），应为 422。
5. 创建设备空 `code/name/kind` 被接受（200），应为 422。
6. 创建规则空 conditions/actions、未知运算符、负 `duration_s/grace_ticks` 被接受（200），应为 422。
7. 手动控制未知 device/action 被接受并发布（200 pending），应拒绝。
8. 手动补签空 `student_label`、非法 `result`、`confidence=9.9` 被接受（200），应为 422。
9. `GET /api/control/logs?limit=-1` 返回全部日志（SQLite `LIMIT -1`），应为 422。

另有口径说明（非缺陷断言）：登录失败为 HTTP 200 + 信封 `code=401`；422 校验错误与未知路由 404 不走信封格式（FastAPI 默认 `detail`）；`focus_sim` 的 0.60 下限在系数 0.03、窗口 12 条（最多 11 次变化，最低 0.67）下实际够不到。

## 扩充测试（2026-12-10）
- `test_properties.py` 27 项：规则随机不变量、传感器/缓冲/调度/专注度/考勤性质。
- `test_api_matrix.py` 49 项、332 subTest：全端点矩阵、安全与并发。
- `test_mqtt_integration.py` 35 项（默认 34 + soak 跳过 1）、254 subTest：真实 broker/后端/网关、1200 条聚合完整性、断网补传、非法消息。
- `test_frontend_contract.py` 29 项；`test_deployment_config.py` 28 项（静态，未实机 Docker）。
- 合计 281 方法（传感器手动调节新增11项后，280 通过、1 短时 soak 跳过）、691 subTest。轮次记录 `tests/results/rounds.jsonl`，用 `--round` 命名。
- 长稳：`python tests/soak_test.py` 默认有效运行 11400 秒（>3 小时），检查点与断点恢复，状态在 `~/workspace/goals/goal-4/hidden_files/exp4-soak/`；`--status` 查看进度。短时 MQTT soak 见 test_mqtt_integration 的 env 说明。
- 生命周期文档：`docs/TEST_PLAN.md`、`docs/TRACEABILITY.md`、`docs/DEFECT_LOG.md`。
