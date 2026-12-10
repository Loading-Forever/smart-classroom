# 实验四测试记录表

> 本表为索引页。全部用例已按“一条用例一份记录”拆分，明细见 `docs/exp4-test-records/`，每份记录含测试目的、步骤、请求报文、预期结果、实测响应（含状态码、耗时、响应片段）与结论。脚本 `tests/exp4_live_test.py` 可整体复现，原始数据 `tests/results/exp4_live_result.json`。

## 一、基础冒烟用例（阶段一）

| 用例 | 内容 | 结果 |
|---|---|---|
| SMK-01 | 基础功能启动测试 | 通过 |
| SMK-02 | 输入边界值测试，未出现崩溃 | 通过 |
| SMK-03 | 异常数据容错测试，系统正常提示报错 | 通过 |

## 二、线上环境接口测试（阶段二 · 逐条拆分）

- **执行时间**：2026-12-10 19:23（UTC+8）
- **被测对象**：Azure northcentralus 线上部署，公网 HTTP 80 端口
- **测试账号**：admin / teacher / student（种子账号）
- **测试原则**：只做只读请求与被拒绝的非法/越权请求，不写入、不污染演示数据
- **执行结果**：共 34 条用例，通过 31 条，不通过 3 条（3 条失败指向同一缺陷 D27，见第四节）
- **明细目录**：[`docs/exp4-test-records/`](docs/exp4-test-records/)

| 编号 | 用例 | 模块 | 结果 | 记录 |
|---|---|---|---|---|
| TC-G1-01 | admin 正确账号 | 登录认证 | 通过 | [TC-G1-01.md](docs/exp4-test-records/TC-G1-01.md) |
| TC-G1-02 | teacher 正确账号 | 登录认证 | 通过 | [TC-G1-02.md](docs/exp4-test-records/TC-G1-02.md) |
| TC-G1-03 | student 正确账号 | 登录认证 | 通过 | [TC-G1-03.md](docs/exp4-test-records/TC-G1-03.md) |
| TC-G2-01 | 错误口令 | 登录认证 · 失败等价类 | 通过 | [TC-G2-01.md](docs/exp4-test-records/TC-G2-01.md) |
| TC-G2-02 | 空用户名 | 登录认证 · 失败等价类 | 通过 | [TC-G2-02.md](docs/exp4-test-records/TC-G2-02.md) |
| TC-G2-03 | 空口令 | 登录认证 · 失败等价类 | 通过 | [TC-G2-03.md](docs/exp4-test-records/TC-G2-03.md) |
| TC-G2-04 | 未知用户 | 登录认证 · 失败等价类 | 通过 | [TC-G2-04.md](docs/exp4-test-records/TC-G2-04.md) |
| TC-G2-05 | 缺 password 字段 | 登录认证 · 失败等价类 | 通过 | [TC-G2-05.md](docs/exp4-test-records/TC-G2-05.md) |
| TC-G2-06 | 超长用户名(500字符) | 登录认证 · 失败等价类 | 通过 | [TC-G2-06.md](docs/exp4-test-records/TC-G2-06.md) |
| TC-G2-07 | SQL注入串用户名 | 登录认证 · 失败等价类 | 通过 | [TC-G2-07.md](docs/exp4-test-records/TC-G2-07.md) |
| TC-G2-08 | 错误 Content-Type | 登录认证 · 失败等价类 | 通过 | [TC-G2-08.md](docs/exp4-test-records/TC-G2-08.md) |
| TC-G3-01 | 用户名 ADMIN 大写变体 | 登录认证 · 用户名大小写 | **不通过** | [TC-G3-01.md](docs/exp4-test-records/TC-G3-01.md) |
| TC-G3-02 | 用户名 Admin 大写变体 | 登录认证 · 用户名大小写 | **不通过** | [TC-G3-02.md](docs/exp4-test-records/TC-G3-02.md) |
| TC-G3-03 | 用户名 aDmIn 大写变体 | 登录认证 · 用户名大小写 | **不通过** | [TC-G3-03.md](docs/exp4-test-records/TC-G3-03.md) |
| TC-G4-01 | 无token访问 /api/sensor/latest | 鉴权 · 未授权与伪造令牌 | 通过 | [TC-G4-01.md](docs/exp4-test-records/TC-G4-01.md) |
| TC-G4-02 | 无token访问 /api/alarms | 鉴权 · 未授权与伪造令牌 | 通过 | [TC-G4-02.md](docs/exp4-test-records/TC-G4-02.md) |
| TC-G4-03 | 无token访问 /api/devices | 鉴权 · 未授权与伪造令牌 | 通过 | [TC-G4-03.md](docs/exp4-test-records/TC-G4-03.md) |
| TC-G4-04 | 无token访问 /api/rules | 鉴权 · 未授权与伪造令牌 | 通过 | [TC-G4-04.md](docs/exp4-test-records/TC-G4-04.md) |
| TC-G4-05 | 伪造token 'abc' | 鉴权 · 未授权与伪造令牌 | 通过 | [TC-G4-05.md](docs/exp4-test-records/TC-G4-05.md) |
| TC-G4-06 | 伪造token 'demo-' | 鉴权 · 未授权与伪造令牌 | 通过 | [TC-G4-06.md](docs/exp4-test-records/TC-G4-06.md) |
| TC-G4-07 | 伪造token 'demo-admin' | 鉴权 · 未授权与伪造令牌 | 通过 | [TC-G4-07.md](docs/exp4-test-records/TC-G4-07.md) |
| TC-G4-08 | 伪造token 'Bearer x' | 鉴权 · 未授权与伪造令牌 | 通过 | [TC-G4-08.md](docs/exp4-test-records/TC-G4-08.md) |
| TC-G5-01 | 学生创建规则 | 权限 · 越权与只读放行 | 通过 | [TC-G5-01.md](docs/exp4-test-records/TC-G5-01.md) |
| TC-G5-02 | 学生创建设备 | 权限 · 越权与只读放行 | 通过 | [TC-G5-02.md](docs/exp4-test-records/TC-G5-02.md) |
| TC-G5-03 | 教师创建设备 | 权限 · 越权与只读放行 | 通过 | [TC-G5-03.md](docs/exp4-test-records/TC-G5-03.md) |
| TC-G5-04 | 教师创建规则 | 权限 · 越权与只读放行 | 通过 | [TC-G5-04.md](docs/exp4-test-records/TC-G5-04.md) |
| TC-G5-05 | 学生读传感器(应可读) | 权限 · 越权与只读放行 | 通过 | [TC-G5-05.md](docs/exp4-test-records/TC-G5-05.md) |
| TC-G5-06 | 教师读告警(应可读) | 权限 · 越权与只读放行 | 通过 | [TC-G5-06.md](docs/exp4-test-records/TC-G5-06.md) |
| TC-G6-01 | 历史 minutes=-5 | 查询边界 | 通过 | [TC-G6-01.md](docs/exp4-test-records/TC-G6-01.md) |
| TC-G6-02 | 历史 minutes=0 | 查询边界 | 通过 | [TC-G6-02.md](docs/exp4-test-records/TC-G6-02.md) |
| TC-G6-03 | 历史 minutes=99999 | 查询边界 | 通过 | [TC-G6-03.md](docs/exp4-test-records/TC-G6-03.md) |
| TC-G6-04 | 考勤 非法日期 | 查询边界 | 通过 | [TC-G6-04.md](docs/exp4-test-records/TC-G6-04.md) |
| TC-G6-05 | 历史 minutes=abc | 查询边界 | 通过 | [TC-G6-05.md](docs/exp4-test-records/TC-G6-05.md) |
| TC-G7-01 | 未知路由 | 路由容错 | 通过 | [TC-G7-01.md](docs/exp4-test-records/TC-G7-01.md) |

## 三、业务数据快照（实测只读）

| 数据项 | 实测值 |
|---|---|
| 教室 | 101 |
| 温度 | 平均 23.87℃（23.8~23.9） |
| 湿度 | 平均 44.0%（43.6~44.7） |
| 光照 | 平均 851.3 lux（838.0~861.0） |
| CO2 | 平均 891.3 ppm（884.0~896.0） |
| 在室人数 | 35 人 |
| 专注度（模拟） | 0.82（原型按在室人数稳定性推导，非真实测量） |
| 告警总数 / 未确认 | 5 / 5 条 |

## 四、健康接口性能小测（顺序 30 次）

| 指标 | 数值 |
|---|---|
| 样本数 | 30 |
| 错误率 | 0.0 |
| p50 | 549.7 ms |
| p95 | 2378.8 ms |
| 最小 / 平均 / 最大 | 494.8 / 896.1 / 2589.1 ms |

> 说明：上述数字为经公网访问线上单机部署的结果，延迟明显高于报告第 4 章本机隔离环境的毫秒级数字，主要来自公网链路与代理跳转，不代表服务端处理性能；仅用于确认线上服务在高延迟下仍无错误响应（错误率 0）。

## 五、缺陷（本轮新增）

| 编号 | 缺陷描述 | 复现步骤 | 期望 | 实际 | 严重级别 | 建议修复 |
|---|---|---|---|---|---|---|
| D27 | 登录用户名大小写不敏感 | 用 `ADMIN` / `Admin` / `aDmIn` 配 `admin123` 调 `POST /api/auth/login` （TC-G3-01~03） | 用户名不一致应拒绝（code=401） | 三种大小写变体均返回 code=0 登录成功，role=admin | S3 一般（安全相关） | MySQL 默认 `utf8mb4_general_ci` 排序规则使 `WHERE username=?` 大小写不敏感；应对 username 列改用 `utf8mb4_bin`（或 `utf8mb4_0900_as_cs`），或在比对前做区分大小写的规范化 |

> 该缺陷为线上实测发现，报告第 5 章与 `docs/DEFECT_LOG.md` 既有的 26 项缺陷清单未覆盖，已按流程登记，建议纳入下一轮回归。

## 六、测试环境与工具

- 测试机：Windows 11 + Python 3.13，标准库 `urllib`，无第三方依赖
- 脚本：`tests/exp4_live_test.py`（可复现，逐条记录请求与响应）
- 原始结果：`tests/results/exp4_live_result.json`
- 网络：本机代理链路访问 Azure 公网地址

## 七、测试总结

本轮共执行 34 条接口用例，31 条通过，3 条不通过且全部由同一缺陷（登录用户名大小写不敏感）导致。登录失败等价类、鉴权与伪造令牌、越权写入、查询边界、路由容错均符合预期：未授权访问一律 401，越权写入一律 403，非法参数一律 422 且无 500 响应，注入串被参数化查询挡住。系统在公网高延迟下错误率为 0，三角色权限边界在接口层真实生效。原始结果与逐条记录已随提交入库，供复核。

