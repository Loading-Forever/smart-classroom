# 实验四部署说明（Azure 单机 Docker Compose）

目标机器：Azure Standard_B2als_v2（2 核 4G），Ubuntu 24.04。
全栈 5 个容器，只有前端 80 端口对外，其余服务只在容器网络内互通。

## 架构与端口

| 服务 | 镜像/构建 | 容器内端口 | 对外公开 | 说明 |
|---|---|---|---|---|
| frontend | Dockerfile.frontend（Vue 3 构建 + 非 root nginx） | 8080 | **80** | 静态文件 + 同源反代 `/api` 到 backend |
| backend | Dockerfile.backend（FastAPI，单 worker） | 8000 | 否 | 连 MySQL、订阅 EMQX |
| gateway | Dockerfile.gateway（`python -m gateway.main`） | 无 | 否 | 传感器模拟、规则引擎、断网缓冲 |
| emqx | emqx/emqx:5.8 | 1883 | 否 | MQTT broker，Dashboard 18083 也不公开 |
| mysql | mysql:8.0 | 3306 | 否 | 业务库 smart_classroom |

网络划分：`frontend_net` 只连 frontend 与 backend；`backend_net` 连
backend、gateway、emqx、mysql 且设为 `internal: true`（无外网出口）。
数据持久化用命名卷：`mysql-data`、`emqx-data`、`emqx-log`、`gateway-data`
（网关断网缓冲库）。所有服务 `restart: unless-stopped`，日志轮转
（单文件 10MB、保留 3 个），避免把小磁盘写满。

内存预算（`mem_limit` 上限之和约 2.7G，给系统与 Docker 留约 1.3G）：
MySQL 1G（InnoDB 缓冲池 256M、关 performance_schema 与 X 协议插件、
连接数上限 50）、EMQX 768M（Erlang 运行时，本栈没有 JVM 服务）、
backend 512M、gateway 256M、frontend 128M。

## 部署步骤

### 1. Azure 侧放行端口

虚拟机网络安全组（NSG）入站只放行：

- 22（SSH，来源尽量限定为自己的公网 IP）；
- 80（HTTP，演示访问）。

**不要**放行 3306、1883、18083、8000——这些端口在宿主机上根本没有监听，
放行了也没有用，只会扩大攻击面。

### 2. 安装 Docker（Ubuntu 24.04）

```bash
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-v2 git
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"   # 重新登录后生效；docker 组等同 root 权限，只给自己
docker --version && docker compose version
```

### 3. 拉代码、配口令

```bash
git clone <仓库地址> smart-classroom
cd smart-classroom
cp .env.example .env
chmod 600 .env
```

编辑 `.env`，把三个占位符换成互不相同的随机口令，生成方式：
`openssl rand -hex 24`（只用十六进制字符，拼进 DATABASE_URL 时不用转义）。
口令缺失或留空时 `docker compose` 会直接报错拒绝启动，不会用弱口令凑合。
`.env` 绝不提交 git——提交前确认 `.gitignore` 含有 `.env` 一行，
并用 `git status` 检查它没有出现在待提交列表里。

### 4. 构建并启动

```bash
docker compose up -d --build
docker compose ps        # 等各服务变 healthy（MySQL 首次初始化约 1 分钟）
```

启动顺序由健康检查把关：MySQL 与 EMQX 健康后 backend 才启动，
EMQX 与 backend 健康后 gateway 才启动（避免网关先触发的告警无人订阅而丢失）；frontend 只要 backend 容器已启动就先起，
nginx 用 Docker 内置 DNS 动态解析 backend，后端重建换 IP 不用重启前端。

### 5. 验证

```bash
curl -s http://127.0.0.1/api/health     # 期望 code=0，data.db="ok"，broker_connected=true
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/   # 期望 200
sudo ss -tlnp | grep -E ':(80|3306|1883|8000|18083)\b'       # 期望只有 80 在监听
docker compose logs -f backend gateway  # 看传感器数据是否持续入库、网关是否已连 MQTT
```

浏览器打开 `http://<虚拟机公网 IP>/` 即可演示。

## 日常运维

```bash
docker compose ps                    # 状态与健康
docker compose logs -f --tail=100 backend   # 看某个服务日志
docker compose restart gateway       # 重启单个服务
docker compose exec mysql mysql -u smart -p smart_classroom   # 进库排查（口令交互输入）
```

注意：单独重建/重启 gateway 后，它先用镜像内自带的 rules.json；
backend 在 MQTT 连接建立时会全量下发规则，所以重建 gateway 后
顺手 `docker compose restart backend` 即可让规则与库里一致。

需要看 EMQX Dashboard 时不要改主 compose 长期公开端口，临时用
override 文件把 18083 只绑到宿主机回环地址，再经 SSH 隧道访问，用完删掉：

```bash
cat > docker-compose.override.yml <<'YAML'
services:
  emqx:
    ports:
      - "127.0.0.1:18083:18083"
YAML
docker compose up -d emqx
# 本机：ssh -L 18083:127.0.0.1:18083 <user>@<虚拟机公网 IP>，再开 http://127.0.0.1:18083
# 用完：rm docker-compose.override.yml && docker compose up -d emqx
```

## 更新与回滚

更新到新版本，推荐直接用脚本（已含环境自检、数据库备份、健康校验、失败即停）：

```bash
cd ~/smart-classroom          # 仓库目录
./scripts/deploy_update.sh --with-rules
```

脚本依次做：检查 `.env` 三项口令是否齐全 → 记下当前提交号（回滚用）→
`git pull` → 逻辑备份数据库到 `/tmp` → `docker compose up -d --build` →
逐个等五个服务 healthy → 补规则复位动作并重启网关 → 复核 `/api/health` 与首页。
任何一步不通过会立刻停下并打印日志与回滚命令。首次可在前面加 `--dry-run` 只演练不执行。

手工更新（等价）：

```bash
git pull
docker compose up -d --build
docker compose ps
curl -s http://127.0.0.1/api/health
```

### 从“无复位动作”版本升级（规则响应变灵敏）

这一版把阈值规则改成“命中即执行、回落即关闭”：规则动作支持 `when="reset"`（复位动作），
网关收到演示手动设定后立即评估一次，不再等 5 秒采集周期；前端看板改为 1 秒刷新。

新库由 seed 自动带上复位动作；**已有数据库**（数据卷保留）需要补一次，否则 CO2 回落后新风不会自动关：

```bash
docker compose exec backend python /app/scripts/patch_rule_reset_actions.py          # 先看要改什么
docker compose exec backend python /app/scripts/patch_rule_reset_actions.py --apply  # 写库并同步网关
```

不想用脚本时，也可以在“规则配置”页逐条编辑，给动作加一条“复位时 关”的效果等同。
验证：监控大屏把 CO₂ 调到 1200 → 1 秒内新风变开；调到 900 → 1 秒内新风变关。

注意：本次改动只涉及规则动作与轮询间隔，**不改表结构**，回滚老版本无需迁移数据。

#### 升级后请删掉过渡用的「CO2恢复正常关新风」

在无法登录虚拟机的阶段，线上用一条独立规则（`co2 < 950 AND smoke == false` → 新风关，
规则 id 通常为 7）临时补上了「回落关新风」。这一版给 R1 补的复位动作与它功能重叠，
两者同时存在不会冲突（都下发"关"），但属于冗余，部署完成后应删除，避免答辩时被问"为何两条规则做同一件事"：

```bash
# 用 admin token，或直接在「规则配置」页面删除「CO2恢复正常关新风」
curl -X DELETE -H "Authorization: Bearer <admin token>" http://127.0.0.1/api/rules/7
```

背景与验证数据见 `docs/HOTFIX-2026-12-10-co2-reset.md`；改动前后可用
`python scripts/verify_rule_response.py` 复测响应耗时。

回滚到上一个可用版本（数据卷不动，业务数据保留）：

```bash
git log --oneline -5                 # 找到上一个可用提交
git checkout <提交号>
docker compose up -d --build
curl -s http://127.0.0.1/api/health
```

注意：后端启动时只做建表（create_all），没有数据库迁移机制。
如果新版本改了表结构，回滚前先确认旧代码能兼容新表；
不确定时先按下面备份，再回滚。

备份与恢复（逻辑备份，演示规模足够）：

```bash
docker compose exec -T mysql sh -c 'mysqldump -u root -p"$MYSQL_ROOT_PASSWORD" smart_classroom' > backup.sql
# 口令取自容器内环境变量，不用在宿主机 shell 里再输一遍
docker compose exec -T mysql mysql -u root -p smart_classroom < backup.sql   # 恢复
```

切记：`docker compose down -v` 会连命名卷一起删（数据库、缓冲全没），
日常停机、回滚、更新都不要带 `-v`。

## 停机省额度

学生订阅额度有限，不演示时按需要选一档：

1. 只停应用（虚拟机还开着，仍计费）：`docker compose down`
   （不带 `-v`，下次 `docker compose up -d` 数据还在）。
2. 停虚拟机省计算费（推荐）：在 Azure 门户对虚拟机执行「停止」，
   或 `az vm deallocate -g <资源组> -n <虚拟机名>`。
   必须是 deallocate（释放）才停计算计费；操作系统内关机或
   `az vm stop`（不释放）仍按运行计费。释放后磁盘与静态公网 IP
   仍有少量费用，动态公网 IP 释放后可能变化，下次启动注意看新 IP。
3. 实验彻底结束：删除整个资源组，磁盘、IP 一并清除，不再产生费用；
   删除前确认代码已推到 GitHub、需要的数据已备份到本地。

重新演示时：启动虚拟机 → SSH 登录 → `cd smart-classroom && docker compose up -d`
（容器设了 unless-stopped，虚拟机重启后 Docker 会自动把它们拉起来，
一般不用手动执行）。

## 安全边界与已知限制

- 对外只有 80 端口；MySQL、EMQX（含 Dashboard）、backend、gateway
  不映射宿主机端口，且在无外网出口的 internal 网络里。
- 所有口令只存在于虚拟机上的 `.env`（权限 600），仓库与镜像里没有口令；
  `.dockerignore` 也把 `.env`、本地数据库、日志挡在构建上下文之外。
- MQTT 客户端当前不带凭据，EMQX 允许匿名连接，靠内网隔离兜底。
  若将来要把 1883 对外映射，必须先给 EMQX 配认证、给 backend/gateway
  配 MQTT 账号口令，否则任何人都能伪造传感器数据与控制命令。
- 本站是 HTTP 明文，没有 TLS；登录 token 与口令在网络上可被窃听。
  只适合课程演示，不要在上面放真实数据；要长期公开需加域名与 HTTPS。
- 应用层仍是原型级实现：演示账号由种子数据创建、口令明文存储、
  token 为 demo 前缀格式（见 platform/app/auth.py、seed.py）。
  部署隔离只能降低暴露面，不能替代生产级的口令哈希与 JWT；
  演示结束后及时按上节停机或删资源组。
- backend、gateway、frontend 以非 root 用户运行并 drop 全部 Linux
  capabilities；backend 与 frontend 文件系统只读。gateway 需要写
  rules.json 与缓冲库，故不设只读。
- 构建期在 2 核 4G 上跑 `npm ci` 与 Vite 构建可能吃内存，
  Dockerfile.frontend 已限制 Node 堆上限；若仍 OOM，
  可临时加 2G swap 文件再构建，或在本地构建镜像后推送/导出导入。

## 常见问题

- `/api` 返回 502：backend 还没就绪或已退出，先 `docker compose ps`
  与 `docker compose logs backend`；多为 MySQL 未健康或 `.env` 口令不一致
  （改过 MYSQL_PASSWORD 后旧数据卷里的账号口令不会自动跟着变，
  要么改回原口令，要么进 MySQL 手动改账号口令；删卷重建会丢数据，慎用）。
- 页面能开、数据不更新：看 `docker compose logs gateway` 是否连上 MQTT，
  以及 `/api/health` 的 broker_connected 是否为 true。
- 80 端口被占用：`sudo ss -tlnp | grep :80` 找出占用进程，
  停掉宿主机上自带的 nginx/apache 后再 `docker compose up -d`。

## Azure 实机部署记录（2026-12-10）
已在 northcentralus Standard_B2als_v2（Ubuntu 24.04.5，Docker 29.1.3，Compose 2.40.3）完成全栈 build/up：五服务 healthy，公网 http://smart-classroom-exp4-yzq.northcentralus.cloudapp.azure.com/ 返回 200，/api/health 为 db=ok、broker_connected=true，宿主机仅监听 22/80。实机发现并修复 D24（MySQL healthcheck.sh 缺失）、D25（网关启动顺序丢告警），见 DEFECT_LOG.md。
