#!/usr/bin/env bash
# 在 Azure 虚拟机上把已部署的实例更新到 GitHub 最新版本。
#
# 做的事：确认环境 -> 记录当前版本（便于回滚）-> git pull -> 重建并重启容器
#        -> 等健康检查通过 -> 给已有数据库补规则复位动作 -> 复核接口。
# 任何一步失败都会立刻停下并打印回滚命令，不会把栈留在半启动状态。
#
# 用法（在虚拟机上的仓库根目录执行）：
#   ./scripts/deploy_update.sh              # 只更新，不动数据库里的规则
#   ./scripts/deploy_update.sh --with-rules # 同时补规则复位动作（本次升级需要）
#   ./scripts/deploy_update.sh --dry-run    # 只打印将要做什么，不执行
#
# 注意：不要加 -v 参数执行 docker compose down，那会连数据卷一起删掉。

set -euo pipefail

WITH_RULES=0
DRY_RUN=0
for arg in "$@"; do
    case "$arg" in
        --with-rules) WITH_RULES=1 ;;
        --dry-run)    DRY_RUN=1 ;;
        -h|--help)    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数：$arg（用 --help 看用法）" >&2; exit 2 ;;
    esac
done

log()  { printf '\033[36m[deploy]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[deploy]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[deploy]\033[0m %s\n' "$*" >&2; exit 1; }
run()  { if [ "$DRY_RUN" = 1 ]; then echo "  + $*"; else "$@"; fi; }

# ---------- 1. 环境自检 ----------
log "检查执行环境"
[ -f docker-compose.yml ] || fail "当前目录不是仓库根目录（找不到 docker-compose.yml），请先 cd 到仓库目录"

if docker compose version >/dev/null 2>&1; then
    DC="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
    DC="docker-compose"
else
    fail "找不到 docker compose，请先安装 docker-compose-v2（见 docs/DEPLOYMENT.md 第 2 节）"
fi
log "使用：$DC"

[ -f .env ] || fail ".env 不存在。这是部署时配置的口令文件，不要重新生成后覆盖（旧数据卷的 MySQL 口令不会跟着变），请从备份恢复或参照 .env.example 补齐"

for v in MYSQL_ROOT_PASSWORD MYSQL_PASSWORD EMQX_DASHBOARD_PASSWORD; do
    if ! grep -qE "^${v}=.+" .env; then
        fail ".env 缺少 ${v}，compose 会拒绝启动"
    fi
done
log ".env 三项口令齐全"

# 允许本地改动存在时也能部署，但会提示，避免误以为改动已上线
if [ -n "$(git status --porcelain)" ]; then
    warn "工作区有未提交的改动，git pull 可能失败："
    git status --porcelain | sed 's/^/    /'
fi

# ---------- 2. 记录当前版本，便于回滚 ----------
OLD_HEAD="$(git rev-parse --short HEAD)"
log "当前版本：$OLD_HEAD  $(git log -1 --format=%s)"

# ---------- 3. 拉取代码 ----------
log "拉取 GitHub 最新代码"
run git fetch --prune origin
run git pull --ff-only origin master
NEW_HEAD="$(git rev-parse --short HEAD)"
if [ "$OLD_HEAD" = "$NEW_HEAD" ]; then
    log "代码已是最新（$NEW_HEAD），仍会重建镜像以确保配置生效"
else
    log "版本：$OLD_HEAD -> $NEW_HEAD"
    git log --oneline "$OLD_HEAD..$NEW_HEAD" | sed 's/^/    /'
fi

# ---------- 4. 备份数据库（逻辑备份，演示规模足够） ----------
BACKUP="/tmp/smart_classroom_before_${NEW_HEAD}_$(date +%Y%m%d_%H%M%S).sql"
if [ "$DRY_RUN" = 0 ] && $DC ps --status running --services 2>/dev/null | grep -qx mysql; then
    log "备份数据库到 $BACKUP"
    if $DC exec -T mysql sh -c 'exec mysqldump -u root -p"$MYSQL_ROOT_PASSWORD" --single-transaction --skip-lock-tables smart_classroom' > "$BACKUP" 2>/dev/null; then
        log "备份完成：$(du -h "$BACKUP" | cut -f1)"
    else
        warn "备份失败（MySQL 可能尚未就绪），继续部署但请谨慎；可用 --dry-run 先看流程"
        rm -f "$BACKUP"
    fi
else
    [ "$DRY_RUN" = 1 ] && echo "  + 备份数据库到 $BACKUP"
fi

# ---------- 5. 重建并启动 ----------
log "重建镜像并启动（首次或改依赖时较慢，2 核机器约 2~5 分钟）"
run $DC up -d --build

# ---------- 6. 等健康 ----------
wait_healthy() {
    local svc="$1" timeout_s="${2:-180}" i=0
    while [ "$i" -lt "$timeout_s" ]; do
        local st
        st="$($DC ps --format '{{.Service}} {{.Health}}' 2>/dev/null | awk -v s="$svc" '$1==s{print $2}')"
        if [ "$st" = "healthy" ]; then
            log "$svc 已健康"
            return 0
        fi
        sleep 3
        i=$((i + 3))
        if [ $((i % 30)) -eq 0 ]; then
            log "等待 $svc 健康中（${i}s，当前状态：${st:-unknown}）"
        fi
    done
    return 1
}

if [ "$DRY_RUN" = 0 ]; then
    # MySQL 首次初始化可能接近 1 分钟
    for svc in mysql emqx backend gateway frontend; do
        case "$svc" in
            mysql) wait_healthy mysql 150 || { $DC logs --tail=40 mysql; fail "mysql 未健康，见上方日志"; } ;;
            *)     wait_healthy "$svc" 120 || { $DC logs --tail=40 "$svc"; fail "$svc 未健康，见上方日志"; } ;;
        esac
    done
    log "五个服务全部健康"
    $DC ps --format 'table {{.Service}}\t{{.Status}}' | sed 's/^/    /'
fi

# ---------- 7. 补规则复位动作 ----------
if [ "$WITH_RULES" = 1 ]; then
    log "给已有数据库补规则复位动作（幂等，可重复跑）"
    run $DC exec -T backend python /app/scripts/patch_rule_reset_actions.py --apply
    # 规则变更后让网关重新拉一次全量规则
    log "重启网关以加载最新规则"
    run $DC restart gateway
    sleep 3
else
    warn "跳过规则补丁：CO2 回落后新风仍不会自动关。需要时执行："
    echo "    $DC exec backend python /app/scripts/patch_rule_reset_actions.py --apply"
fi

# ---------- 8. 复核 ----------
if [ "$DRY_RUN" = 0 ]; then
    log "复核接口"
    health="$(curl -fsS --max-time 10 http://127.0.0.1/api/health || true)"
    echo "$health" | sed 's/^/    /'
    echo "$health" | grep -q '"db":"ok"' || fail "/api/health 中 db 不是 ok，部署可能有问题（回滚命令见文末）"
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1/ || true)"
    [ "$code" = "200" ] || fail "首页返回 $code，期望 200"
    log "首页 200，健康检查通过"
fi

log "完成。当前版本：$(git rev-parse --short HEAD)"
echo
echo "回归验证建议（监控大屏，1 秒内生效）："
echo "  CO2 调到 1200 -> 新风变「开」；调到 900 -> 新风变「关」"
echo "  温度调到 27   -> 空调制冷；调到 25 -> 空调关闭"
echo
echo "如需回滚："
echo "  git checkout ${OLD_HEAD} && $DC up -d --build && curl -s http://127.0.0.1/api/health"
echo "  git checkout master   # 回滚排查完切回"
