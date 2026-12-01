# 外部模型使用记录（AI_USAGE.md）

用途限定：代码骨架与交叉复查。严禁外传身份、账号、密码、密钥——本任务不涉及这些，
以下调用均未发送任何账号、密码、密钥或个人信息。

## 1. DeepSeek：mqtt_sub.py 设计 second-opinion（已尝试，未成功）

- 工具：`python3 ~/workspace/custom-connectors/custom.legacy-deepseek/bin/deepseek_ask.py`
  （先在原目录外执行一次，又 cd 进 bin 目录执行一次，均失败）
- 提示词大意：请审 MQTT 订阅入库设计的 5 个要点（on_connect 线程发全量规则、
  publish 加锁+wait_for_publish、分钟桶聚合增量均值、replayed 计数、
  control/result 按 device 匹配最近 pending 日志、人数不变不写 occupancy），
  逐条给 verdict，不重写代码。
- 结果：**调用失败，未获得任何评审意见**。两次均报：
  `ModuleNotFoundError: No module named 'dynamic_credentials'`
  （deepseek_ask.py 第 15 行 import dynamic_credentials；该模块在
  ~/workspace/custom-connectors 下找不到）。属连接器脚本自身缺失依赖，
  与提示词无关。
- 采纳/修改：无（未获得输出）。mqtt_sub.py 的可靠性检查改为人工自查：
  聚合增量均值公式、pending 匹配、replayed 计数均由冒烟测试第 3、5 项实测覆盖通过。

## 2. Gemini：一句话连通性测试（已尝试，未成功）

- 工具：`python3 ~/workspace/custom-connectors/custom.legacy-gemini/bin/gemini_ask.py`
- 提示词：`1+1等于几？`
- 结果：**同样失败**，同款报错 `ModuleNotFoundError: No module named 'dynamic_credentials'`
  （gemini_ask.py 第 15 行）。两个外部模型 CLI 在本环境均不可用。
- 采纳/修改：无。

## 结论

本次任务**没有任何外部模型输出被采纳**：DeepSeek/Gemini 两个 CLI 均因缺失
`dynamic_credentials` 模块无法运行。所有代码均为本任务内直接编写，
正确性由 18 项冒烟测试 + 补充 curl 验证实测保证。建议总协调员知会连接器
维护方修复这两个 CLI 的依赖问题。
