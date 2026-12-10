#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证「阈值规则 → 执行器状态」的响应链路，输出真实耗时。

默认验证 CO₂ 双阈值：>1000 开新风、<950 关新风。
用 admin 账号经 /api/sensor/override 改变设定值，轮询 /api/devices 观察执行器状态，
最后恢复自动（reset），不留下设定值。

用法：
    python scripts/verify_rule_response.py
    python scripts/verify_rule_response.py --base http://127.0.0.1 --high 1200 --low 900
    python scripts/verify_rule_response.py --proxy http://127.0.0.1:7892   # 需要走代理时
仅做 override / reset 与只读查询，不修改规则、不重启服务。
"""
import argparse
import json
import time
import urllib.error
import urllib.request


def make_client(base, proxy):
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)

    def call(path, method="GET", body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            resp = opener.open(req, timeout=25)
            return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    return call


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://smart-classroom-exp4-yzq.northcentralus.cloudapp.azure.com")
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin123")
    ap.add_argument("--metric", default="co2")
    ap.add_argument("--high", type=float, default=1200, help="高于阈值、应开启执行器的设定值")
    ap.add_argument("--low", type=float, default=900, help="低于阈值、应关闭执行器的设定值")
    ap.add_argument("--device", default="fresh_air")
    ap.add_argument("--timeout", type=float, default=20, help="单次等待上限（秒）")
    args = ap.parse_args()

    call = make_client(args.base, args.proxy)
    st, d = call("/api/auth/login", "POST", {"username": args.user, "password": args.password})
    if st != 200:
        raise SystemExit(f"登录失败 HTTP {st}: {d}")
    tk = d["data"]["token"]

    def state():
        st, dv = call("/api/devices", token=tk)
        for x in dv["data"]:
            if x["code"] == args.device:
                return x["state"]
        return "?"

    def override(value, reset=False):
        st, r = call("/api/sensor/override", "POST",
                     {"metric": args.metric, "value": None if reset else value, "reset": reset},
                     token=tk)
        return st

    def wait_for(expect):
        t0 = time.time()
        while time.time() - t0 < args.timeout:
            if state() == expect:
                return time.time() - t0
            time.sleep(1.2)
        return None

    print(f"设备={args.device}  指标={args.metric}  起始状态={state()}")
    print(f"告警总数={len(call('/api/alarms', token=tk)[1]['data'])}")

    # 先落到低位，确保从"关"开始，才能测出真实的开启耗时
    print(f"\n[1] {args.metric}={args.low} -> 期望 {args.device}=off")
    override(args.low)
    t_off_pre = wait_for("off")
    print(f"    {args.device}={state()}  耗时={'-' if t_off_pre is None else f'{t_off_pre:.1f}s'}")

    print(f"\n[2] {args.metric}={args.high} -> 期望 {args.device}=on")
    override(args.high)
    t_on = wait_for("on")
    print(f"    {args.device}={state()}  耗时={'-' if t_on is None else f'{t_on:.1f}s'}")

    print(f"\n[3] {args.metric}={args.low} -> 期望 {args.device}=off")
    override(args.low)
    t_off = wait_for("off")
    print(f"    {args.device}={state()}  耗时={'-' if t_off is None else f'{t_off:.1f}s'}")

    print("\n[4] 恢复自动")
    override(None, reset=True)
    time.sleep(8)
    st, latest = call("/api/sensor/latest", token=tk)
    val = latest["data"].get(args.metric)
    if isinstance(val, dict):
        val = val.get("avg")
    print(f"    {args.metric}={val}  {args.device}={state()}")

    fmt = lambda x: "未达成" if x is None else f"{x:.1f}s"
    print(f"\n结果：开 {fmt(t_on)} / 关 {fmt(t_off)}")
    return 0 if (t_on is not None and t_off is not None) else 1


if __name__ == "__main__":
    raise SystemExit(main())
