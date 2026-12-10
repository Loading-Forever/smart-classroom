"""统一入口：组件测试 + API 功能/等价类测试 + 性能/并发小测。

结果写 tests/results/latest.json 并打印汇总；任一失败/错误/意外通过/
性能不达标时退出码非 0。已知缺陷以 expected failure 计，不算失败，
但会逐条列进 JSON 的 known_defects_expected_failures。
"""
import json
import os
import sys
import time
import unittest
from datetime import datetime, timezone

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS_DIR)
sys.path.insert(0, TESTS_DIR)
sys.path.insert(0, REPO)

import perf_test
import test_api
import test_components


def run_suite(module):
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    runner = unittest.TextTestRunner(verbosity=1)
    result = runner.run(suite)
    failed = [str(t) for t, _ in result.failures]
    errors = [str(t) for t, _ in result.errors]
    expected = [str(t) for t, _ in result.expectedFailures]
    unexpected = [str(t) for t in result.unexpectedSuccesses]
    skipped = [str(t) for t, _ in result.skipped]
    passed = (result.testsRun - len(failed) - len(errors) - len(expected)
              - len(unexpected) - len(skipped))
    summary = {"total": result.testsRun, "passed": passed,
               "failed": len(failed), "errors": len(errors),
               "skipped": len(skipped),
               "expected_failures": len(expected),
               "unexpected_successes": len(unexpected)}
    details = {"failures": failed, "errors": errors,
               "expected_failures": expected,
               "unexpected_successes": unexpected, "skipped": skipped}
    return summary, details


def main():
    started = time.perf_counter()
    suites = {}
    details = {}
    for name, module in (("components", test_components), ("api", test_api)):
        print(f"\n===== {name} =====", flush=True)
        suites[name], details[name] = run_suite(module)

    print("\n===== performance =====", flush=True)
    try:
        performance = perf_test.run_perf()
    except Exception as exc:  # 性能栈起不来也算失败，写进 JSON
        performance = {"passed": False, "error": repr(exc), "scenarios": {}}
    for name, s in performance.get("scenarios", {}).items():
        print(f"{name}: samples={s['samples']} errors={s['errors']} "
              f"error_rate={s['error_rate']} p50={s['p50_ms']}ms "
              f"p95={s['p95_ms']}ms max={s['max_ms']}ms "
              f"throughput={s['throughput_rps']}rps")

    total = {k: sum(s[k] for s in suites.values()) for k in suites["api"]}
    ok = (total["failed"] == 0 and total["errors"] == 0
          and total["unexpected_successes"] == 0 and performance["passed"])
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration_s": round(time.perf_counter() - started, 2),
        "ok": ok,
        "summary": total,
        "suites": suites,
        "performance": performance,
        "known_defects_expected_failures":
            details["components"]["expected_failures"]
            + details["api"]["expected_failures"],
        "failures": details["components"]["failures"] + details["api"]["failures"],
        "errors": details["components"]["errors"] + details["api"]["errors"],
        "unexpected_successes":
            details["components"]["unexpected_successes"]
            + details["api"]["unexpected_successes"],
    }
    results_dir = os.path.join(TESTS_DIR, "results")
    os.makedirs(results_dir, exist_ok=True)
    out_path = os.path.join(results_dir, "latest.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"\n===== 汇总 =====")
    print(f"组件: {suites['components']}")
    print(f"API : {suites['api']}")
    print(f"总计: total={total['total']} passed={total['passed']} "
          f"failed={total['failed']} errors={total['errors']} "
          f"skipped={total['skipped']} "
          f"expected_failures(已知缺陷)={total['expected_failures']} "
          f"unexpected_successes={total['unexpected_successes']}")
    print(f"性能: {'PASS' if performance['passed'] else 'FAIL'}"
          f"（p95 门槛 {performance.get('p95_limit_ms')}ms，错误率须为 0）")
    print(f"结果 JSON: {os.path.relpath(out_path, REPO)}")
    print("ALL TESTS PASSED" if ok else "TESTS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
