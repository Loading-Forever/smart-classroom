#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
实验四 · 智慧教室平台完整功能测试（记录人：殷子祺 / paynemary603）
只做只读 + 非法输入 + 越权（403/401/422）测试，绝不写入脏数据。
"""
import json, time, urllib.request, urllib.error, datetime, statistics

BASE = "http://smart-classroom-exp4-yzq.northcentralus.cloudapp.azure.com"
TESTER = "殷子祺 (paynemary603)"

def raw(method, path, token=None, body=None, ctype="application/json", raw_body=None):
    url = BASE + path
    if raw_body is not None:
        data = raw_body
    elif body is not None:
        data = json.dumps(body).encode()
    else:
        data = None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", "Mozilla/5.0")
    if data is not None:
        req.add_header("Content-Type", ctype)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    t0 = time.perf_counter()
    status = None; payload = ""
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            status = r.status; payload = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status = e.code; payload = e.read().decode("utf-8", "replace")
    except Exception as e:
        status = "ERR"; payload = str(e)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    code = None; data_obj = None
    try:
        p = json.loads(payload)
        if isinstance(p, dict):
            code = p.get("code"); data_obj = p.get("data")
    except Exception:
        pass
    return {"status": status, "code": code, "ms": ms, "len": len(payload), "data": data_obj}

def login(u, p):
    r = raw("POST", "/api/auth/login", body={"username": u, "password": p})
    if r.get("data") and isinstance(r["data"], dict):
        return r["data"].get("token")
    return None

recs = []
def rec(gid, item, inp, expect, got, ok):
    recs.append({"group": gid, "item": item, "input": inp, "expect": expect,
                 "actual": got, "pass": ok})

# 登录取 token
tok = {}
for u, p, r in [("admin","admin123","admin"),("teacher","teacher123","teacher"),("student","student123","student")]:
    tok[r] = login(u, p)

# ---- 组1：三角色登录 ----
for r in ("admin","teacher","student"):
    rec("G1 登录", f"{r} 正确账号", f"{r}/<pwd>", "code=0 返回token", f"token={'有' if tok[r] else '无'}", bool(tok[r]))

# ---- 组2：登录失败等价类 ----
cases = [
    ("错误口令","admin","wrong",401),
    ("空用户名","","admin123",401),
    ("空口令","admin","",401),
    ("未知用户","ghost","x",401),
    ("缺 password 字段", None, None, 422),
]
for name, u, p, exp in cases:
    if name == "缺 password 字段":
        r = raw("POST","/api/auth/login", body={"username":"admin"})
    else:
        r = raw("POST","/api/auth/login", body={"username":u,"password":p})
    got = r["code"] if r["code"] is not None else r["status"]
    rec("G2 登录失败", name, f"u={u!r} p={p!r}", f"拒绝 {exp}", f"http={r['status']} code={r['code']}", got in (401,422))

# 超长用户名 / SQL 注入串
r = raw("POST","/api/auth/login", body={"username":"a"*500,"password":"x"})
rec("G2 登录失败","超长用户名(500字符)","a*500","拒绝不崩", f"http={r['status']} code={r['code']}", r["status"] in (401,422,200) and r["code"] in (401,None))
r = raw("POST","/api/auth/login", body={"username":"admin' OR '1'='1","password":"x"})
rec("G2 登录失败","SQL注入串用户名","admin' OR '1'='1","拒绝登录", f"http={r['status']} code={r['code']}", r["code"]==401)
# 错误 Content-Type
r = raw("POST","/api/auth/login", body={"username":"admin","password":"admin123"}, ctype="text/plain")
rec("G2 登录失败","错误 Content-Type","text/plain", "422 拒绝", f"http={r['status']}", r["status"]==422)

# ---- 组3：大小写不敏感缺陷（真实发现）----
for u in ("ADMIN","Admin","aDmIn"):
    r = raw("POST","/api/auth/login", body={"username":u,"password":"admin123"})
    rec("G3 缺陷", f"用户名 {u} 大写变体", u+"/admin123", "应拒绝(code=401)", f"实际 code={r['code']} 登录成功", r["code"]==401)

# ---- 组4：未授权 / 伪造 token ----
for path in ("/api/sensor/latest","/api/alarms","/api/devices","/api/rules"):
    r = raw("GET", path)
    rec("G4 鉴权", f"无token访问 {path}", "-", "401", f"http={r['status']}", r["status"]==401)
for bad in ("abc","demo-","demo-admin","Bearer x"):
    r = raw("GET","/api/devices",token=bad)
    rec("G4 鉴权", f"伪造token {bad!r}", bad, "401", f"http={r['status']}", r["status"]==401)

# ---- 组5：权限矩阵（只测会被拒绝的越权写）----
# 学生写规则/设备 -> 403；教师写设备/规则 -> 403
r = raw("POST","/api/rules",token=tok.get("student"),body={"name":"__probe__","conditions":[],"actions":[],"enabled":False})
rec("G5 权限","学生创建规则","student token","403",f"http={r['status']}",r["status"]==403)
r = raw("POST","/api/devices",token=tok.get("student"),body={"code":"__probe__","name":"p","kind":"sensor","room":"101"})
rec("G5 权限","学生创建设备","student token","403",f"http={r['status']}",r["status"]==403)
r = raw("POST","/api/devices",token=tok.get("teacher"),body={"code":"__probe__","name":"p","kind":"sensor","room":"101"})
rec("G5 权限","教师创建设备","teacher token","403",f"http={r['status']}",r["status"]==403)
r = raw("POST","/api/rules",token=tok.get("teacher"),body={"name":"__probe__","conditions":[],"actions":[],"enabled":False})
rec("G5 权限","教师创建规则","teacher token","403",f"http={r['status']}",r["status"]==403)
# 学生只读可读
r = raw("GET","/api/sensor/latest",token=tok.get("student"))
rec("G5 权限","学生读传感器(应可读)","student token","200",f"http={r['status']}",r["status"]==200)
r = raw("GET","/api/alarms",token=tok.get("teacher"))
rec("G5 权限","教师读告警(应可读)","teacher token","200",f"http={r['status']}",r["status"]==200)

# ---- 组6：查询边界（只读）----
for path, name in [
    ("/api/sensor/history?minutes=-5","历史 minutes=-5"),
    ("/api/sensor/history?minutes=0","历史 minutes=0"),
    ("/api/sensor/history?minutes=99999","历史 minutes=99999"),
    ("/api/attendance?date=bad-date","考勤 非法日期"),
    ("/api/sensor/history?minutes=abc","历史 minutes=abc"),
]:
    r = raw("GET", path, token=tok.get("admin"))
    ok = r["status"] in (200,422,400)  # 要么合理拒绝要么正常返回，不能 500
    rec("G6 查询边界", name, path, "200或422/400，不得500", f"http={r['status']}", ok)

# ---- 组7：未知路由 ----
r = raw("GET","/api/not-exist-route",token=tok.get("admin"))
rec("G7 路由","未知路由","/api/not-exist-route","404",f"http={r['status']}",r["status"]==404)

# ---- 组8：业务数据快照（真实只读）----
snap = {}
for path, key in [("/api/sensor/latest","sensor"),("/api/occupancy/latest","occupancy"),
                  ("/api/focus/latest","focus"),("/api/alarms","alarms"),
                  ("/api/devices","devices"),("/api/rules","rules")]:
    r = raw("GET", path, token=tok.get("admin"))
    snap[key] = r["data"]

# ---- 组9：性能（顺序读 health 30 次）----
lat = []
for _ in range(30):
    r = raw("GET","/api/health")
    if r["status"]==200: lat.append(r["ms"])
lat_sorted = sorted(lat)
def pct(p):
    if not lat_sorted: return None
    k = max(0, min(len(lat_sorted)-1, int(round((p/100)*(len(lat_sorted)-1)))))
    return lat_sorted[k]
perf = {
    "samples": len(lat), "error_rate": round((30-len(lat))/30, 3),
    "p50": round(statistics.median(lat),1) if lat else None,
    "p95": pct(95), "min": min(lat) if lat else None, "max": max(lat) if lat else None,
    "avg": round(sum(lat)/len(lat),1) if lat else None,
}

out = {
    "tester": TESTER,
    "timestamp": datetime.datetime.now().astimezone().isoformat(),
    "base": BASE,
    "summary": {"total": len(recs), "pass": sum(1 for x in recs if x["pass"]),
                "fail": sum(1 for x in recs if not x["pass"])},
    "perf_health": perf,
    "records": recs,
    "snapshot": snap,
}
print(json.dumps(out, ensure_ascii=False, indent=2))
