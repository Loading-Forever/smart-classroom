"""性能/并发小测：隔离栈上打真实 HTTP，输出样本量、延迟分位、错误率。

规模刻意小（课堂原型口径）：顺序读 200、并发读 8x25、登录 50、手控写 30。
通过门槛宽松（错误率 0 且各场景 p95 < 1000ms），目的是回归可见而非压测。
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import IsolatedStack

P95_LIMIT_MS = 1000.0


def _percentile(sorted_ms, pct):
    if not sorted_ms:
        return None
    rank = max(1, int(round(pct / 100.0 * len(sorted_ms))))
    return sorted_ms[min(rank, len(sorted_ms)) - 1]


def _stats(latencies_ms, errors, wall_s):
    ordered = sorted(latencies_ms)
    n = len(ordered)
    return {
        "samples": n,
        "errors": errors,
        "error_rate": round(errors / n, 4) if n else None,
        "mean_ms": round(sum(ordered) / n, 2) if n else None,
        "p50_ms": round(_percentile(ordered, 50), 2) if n else None,
        "p95_ms": round(_percentile(ordered, 95), 2) if n else None,
        "p99_ms": round(_percentile(ordered, 99), 2) if n else None,
        "max_ms": round(ordered[-1], 2) if n else None,
        "throughput_rps": round(n / wall_s, 1) if wall_s > 0 else None,
    }


def _is_error(status, body):
    return status != 200 or not body or body.get("code") != 0


def run_perf():
    scenarios = {}
    with IsolatedStack() as stack:
        admin = stack.login("admin", "admin123")
        teacher = stack.login("teacher", "teacher123")

        # 1) 顺序混合读
        paths = ["/api/devices", "/api/rules", "/api/sensor/latest", "/api/health"]
        lat, errors = [], 0
        t0 = time.perf_counter()
        for i in range(200):
            status, body, elapsed = stack.request(
                "GET", paths[i % len(paths)], token=admin)
            lat.append(elapsed * 1000)
            errors += _is_error(status, body)
        scenarios["sequential_read_mix"] = _stats(lat, errors, time.perf_counter() - t0)

        # 2) 并发读 8 线程 x 25
        lat, errors, lock = [], 0, threading.Lock()

        def worker():
            nonlocal errors
            for _ in range(25):
                status, body, elapsed = stack.request(
                    "GET", "/api/devices", token=admin)
                with lock:
                    lat.append(elapsed * 1000)
                    errors += _is_error(status, body)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        t0 = time.perf_counter()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        scenarios["concurrent_read_8x25"] = _stats(lat, errors, time.perf_counter() - t0)
        scenarios["concurrent_read_8x25"]["concurrency"] = 8

        # 3) 登录
        lat, errors = [], 0
        t0 = time.perf_counter()
        for _ in range(50):
            status, body, elapsed = stack.request(
                "POST", "/api/auth/login",
                body={"username": "teacher", "password": "teacher123"})
            lat.append(elapsed * 1000)
            errors += _is_error(status, body)
        scenarios["login"] = _stats(lat, errors, time.perf_counter() - t0)

        # 4) 手动控制写（含 MQTT 发布到隔离 broker + 写 control_log）
        lat, errors = [], 0
        t0 = time.perf_counter()
        for i in range(30):
            status, body, elapsed = stack.request(
                "POST", "/api/control", token=teacher,
                body={"device": "light", "action": "on" if i % 2 else "off",
                      "params": {"brightness": 80}})
            lat.append(elapsed * 1000)
            errors += _is_error(status, body)
        scenarios["manual_control_write"] = _stats(lat, errors, time.perf_counter() - t0)

    passed = all(s["error_rate"] == 0 and s["p95_ms"] < P95_LIMIT_MS
                 for s in scenarios.values())
    return {"passed": passed, "p95_limit_ms": P95_LIMIT_MS, "scenarios": scenarios}


if __name__ == "__main__":
    import json
    result = run_perf()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["passed"] else 1)
