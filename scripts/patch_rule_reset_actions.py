#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给已有数据库里的种子规则补“复位动作”（回落即关闭执行器）。

背景：规则引擎新增复位动作（actions 项带 when="reset"）。新库由 seed 直接写入；
老库的 6 条种子规则没有复位动作，需要补一次，否则 CO2 回落后新风不会自动关。

用法（在仓库根目录）：
    python scripts/patch_rule_reset_actions.py            # 只打印将要做的改动（dry-run）
    python scripts/patch_rule_reset_actions.py --apply    # 真正写库，并向网关同步规则
幂等：已经有对应复位动作的规则会跳过，可重复执行。
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 后端以 `cd platform && uvicorn app.main:app` 启动，包根是 platform/，这里保持一致
sys.path.insert(0, os.path.join(ROOT, "platform"))

# 规则名 -> 需要在复位时执行的动作（与 gateway/rules.json、seed.RULES 保持一致）
WANTED = {
    "CO2超标开新风": {"device": "fresh_air", "action": "off", "params": {}},
    "温度过高空调制冷": {"device": "ac", "action": "off", "params": {}},
    "温度过低空调制热": {"device": "ac", "action": "off", "params": {}},
}


def main():
    parser = argparse.ArgumentParser(description="给种子规则补复位动作")
    parser.add_argument("--apply", action="store_true", help="真正写库（默认只 dry-run）")
    parser.add_argument("--no-publish", action="store_true",
                        help="写库后不向网关发布 rule/config")
    args = parser.parse_args()

    from app.database import SessionLocal  # noqa: E402  (需在 sys.path 设置后导入)
    from app.models import ControlRule      # noqa: E402

    db = SessionLocal()
    changed = 0
    try:
        for rule in db.query(ControlRule).order_by(ControlRule.id).all():
            want = WANTED.get(rule.name)
            if not want:
                continue
            try:
                actions = json.loads(rule.actions or "[]")
            except ValueError:
                print(f"[跳过] id={rule.id} {rule.name}：actions 不是合法 JSON")
                continue
            if not isinstance(actions, list):
                print(f"[跳过] id={rule.id} {rule.name}：actions 不是列表")
                continue
            if any(isinstance(a, dict) and a.get("when") == "reset"
                   and a.get("device") == want["device"] for a in actions):
                print(f"[跳过] id={rule.id} {rule.name}：已有 {want['device']} 复位动作")
                continue
            actions.append({**want, "when": "reset"})
            print(f"[修改] id={rule.id} {rule.name}：+ 复位时 {want['device']} {want['action']}")
            if args.apply:
                rule.actions = json.dumps(actions, ensure_ascii=False)
                changed += 1
        if args.apply:
            db.commit()
            print(f"已写库，改动 {changed} 条规则")
            if changed and not args.no_publish:
                from app import mqtt_sub
                ok = mqtt_sub.publish_all_rules()
                print("规则已同步到网关" if ok else "规则同步失败（网关离线？下次改规则会重发）")
        else:
            print("dry-run 结束；确认无误后加 --apply 执行")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
