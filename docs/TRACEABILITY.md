# 需求—测试追溯矩阵（UC01–UC14）

| 用例 | 需求 | 主要测试层/文件 | 方法 |
|---|---|---|---|
| UC01 登录与权限 | 三角色登录、学生只读、教师操作、管理员配置 | test_api、test_api_matrix、test_frontend_contract | 等价类、权限矩阵、场景法 |
| UC02 教室与设备管理 | 设备增删改查、状态同步 | test_api、test_api_matrix、test_mqtt_integration | 等价类、边界值、集成 |
| UC03 实时环境监控 | 传感器采集、聚合、最新/历史查询 | test_mqtt_integration、test_api_matrix、soak_test | 场景法、数据完整性、长稳 |
| UC04 规则配置 | 规则增删改查与下发 | test_api、test_api_matrix、test_mqtt_integration | 等价类、边界值、集成 |
| UC05 自动化控制执行 | 阈值/迟滞/duration/grace、动作与回执 | test_components、test_properties、test_mqtt_integration | 基本路径、性质测试 |
| UC06 智能告警 | 告警产生、筛选、确认、补发 | test_api_matrix、test_mqtt_integration、soak_test | 场景法、幂等、长稳 |
| UC07 情景模式与手动控制 | 手动控制、情景应用、控制日志 | test_api、test_api_matrix、soak_test | 等价类、并发/重复 |
| UC08 人脸识别自动考勤 | 模拟考勤窗口、补签、日期查询 | test_components、test_properties、test_api_matrix | 边界值、场景法 |
| UC09 课堂专注度分析 | 模拟评分、最新/历史 | test_components、test_properties、test_api_matrix | 边界值、单调性 |
| UC10 课前自动设备自检 | 四项自检与问题报告 | test_components、test_properties | 基本路径 |
| UC11 课前自动准备 | 课前 20 分钟窗口、防重复、跨午夜 | test_components、test_properties | 边界值、场景法 |
| UC12 边缘数据预处理与聚合上传 | 分钟聚合 avg/min/max/count、replayed | test_mqtt_integration、soak_test | 数据完整性 |
| UC13 边缘断网自治与断点续传 | 本地缓冲、重连补传、告警补发 | test_components、test_properties、test_mqtt_integration、soak_test | 故障注入、长稳 |
| UC14 边缘人数感知与环境联动 | 人数模拟、occupancy、无人规则 | test_properties、test_api_matrix、test_mqtt_integration | 性质测试、场景法 |
| 非功能：性能/可靠性 | 延迟、并发、>3 小时长稳、资源采样 | perf_test、soak_test | 负载、耐久 |
| 非功能：部署安全 | 只公开 80、口令外置、健康检查、卷 | test_deployment_config | 静态配置审查 |
| 非功能：前端可用性 | 路由守卫、角色菜单、API 信封 | test_frontend_contract | 契约测试 |
