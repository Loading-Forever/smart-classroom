"""统一入口：冒烟/组件/性质/API/矩阵/MQTT集成/前端/部署静态/性能。

长稳单独运行 tests/soak_test.py（默认有效时长 3 小时 10 分，带检查点
与断点恢复），不塞进默认入口。结果写 tests/results/latest.json，并向
tests/results/rounds.jsonl 追加一轮记录（轮次名由 --round 或
TEST_ROUND 指定），保留每轮时间、commit、通过/失败与 subTest 场景数。
"""
import argparse, json, os, subprocess, sys, time, unittest
from datetime import datetime, timezone
TESTS_DIR=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(TESTS_DIR)
sys.path.insert(0,TESTS_DIR); sys.path.insert(0,REPO)
import perf_test, test_api, test_api_matrix, test_components, test_deployment_config
import test_frontend_contract, test_mqtt_integration, test_properties
SUITES=(("components",test_components),("properties",test_properties),
        ("api",test_api),("api_matrix",test_api_matrix),
        ("mqtt_integration",test_mqtt_integration),
        ("frontend_contract",test_frontend_contract),
        ("deployment_config",test_deployment_config))
class CountingResult(unittest.TextTestResult):
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw); self.subtests=0; self.subtest_failures=0
    def addSubTest(self,test,subtest,outcome):
        self.subtests+=1
        if outcome is not None: self.subtest_failures+=1
        super().addSubTest(test,subtest,outcome)
def run_suite(module):
    suite=unittest.defaultTestLoader.loadTestsFromModule(module)
    runner=unittest.TextTestRunner(verbosity=1,resultclass=CountingResult)
    t0=time.perf_counter(); result=runner.run(suite); duration=time.perf_counter()-t0
    failed=[str(t) for t,_ in result.failures]; errors=[str(t) for t,_ in result.errors]
    expected=[str(t) for t,_ in result.expectedFailures]
    unexpected=[str(t) for t in result.unexpectedSuccesses]
    skipped=[str(t) for t,_ in result.skipped]
    passed=result.testsRun-len(failed)-len(errors)-len(expected)-len(unexpected)-len(skipped)
    summary={"total":result.testsRun,"passed":passed,"failed":len(failed),
             "errors":len(errors),"skipped":len(skipped),
             "expected_failures":len(expected),"unexpected_successes":len(unexpected),
             "subtests":result.subtests,"subtest_failures":result.subtest_failures,
             "duration_s":round(duration,2)}
    details={"failures":failed,"errors":errors,"expected_failures":expected,
             "unexpected_successes":unexpected,"skipped":skipped}
    return summary,details
def git_commit():
    try: return subprocess.run(["git","rev-parse","--short","HEAD"],cwd=REPO,capture_output=True,text=True,timeout=5).stdout.strip()
    except Exception: return "unknown"
def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--round",default=os.environ.get("TEST_ROUND","manual"))
    ap.add_argument("--skip-perf",action="store_true"); args=ap.parse_args()
    started=time.perf_counter(); suites={}; details={}
    for name,module in SUITES:
        print(f"\n===== {name} =====",flush=True)
        suites[name],details[name]=run_suite(module)
    print("\n===== performance =====",flush=True)
    if args.skip_perf:
        performance={"passed":True,"skipped":True,"scenarios":{}}
    else:
        try: performance=perf_test.run_perf()
        except Exception as exc: performance={"passed":False,"error":repr(exc),"scenarios":{}}
    for name,s in performance.get("scenarios",{}).items():
        print(f"{name}: samples={s['samples']} errors={s['errors']} error_rate={s['error_rate']} p50={s['p50_ms']}ms p95={s['p95_ms']}ms max={s['max_ms']}ms throughput={s['throughput_rps']}rps")
    keys=("total","passed","failed","errors","skipped","expected_failures","unexpected_successes","subtests","subtest_failures")
    total={k:sum(s[k] for s in suites.values()) for k in keys}
    ok=total["failed"]==0 and total["errors"]==0 and total["unexpected_successes"]==0 and performance["passed"]
    report={"generated_at":datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "round":args.round,"git_commit":git_commit(),
            "duration_s":round(time.perf_counter()-started,2),"ok":ok,
            "summary":total,"suites":suites,"performance":performance,
            "known_defects_expected_failures":sum((d["expected_failures"] for d in details.values()),[]),
            "failures":sum((d["failures"] for d in details.values()),[]),
            "errors":sum((d["errors"] for d in details.values()),[]),
            "unexpected_successes":sum((d["unexpected_successes"] for d in details.values()),[])}
    results_dir=os.path.join(TESTS_DIR,"results"); os.makedirs(results_dir,exist_ok=True)
    with open(os.path.join(results_dir,"latest.json"),"w",encoding="utf-8") as f:
        json.dump(report,f,ensure_ascii=False,indent=2); f.write("\n")
    round_record={k:report[k] for k in ("generated_at","round","git_commit","duration_s","ok","summary")}
    round_record["suites"]={n:{k:s[k] for k in ("total","passed","failed","errors","subtests","duration_s")} for n,s in suites.items()}
    round_record["performance_passed"]=performance["passed"]
    with open(os.path.join(results_dir,"rounds.jsonl"),"a",encoding="utf-8") as f:
        f.write(json.dumps(round_record,ensure_ascii=False)+"\n")
    print("\n===== 汇总 =====")
    for n,s in suites.items(): print(f"{n}: {s}")
    print(f"总计: methods={total['total']} passed={total['passed']} failed={total['failed']} errors={total['errors']} subtests={total['subtests']}")
    print(f"性能: {'PASS' if performance['passed'] else 'FAIL'}；轮次={args.round} commit={report['git_commit']} duration={report['duration_s']}s")
    print("ALL TESTS PASSED" if ok else "TESTS FAILED")
    return 0 if ok else 1
if __name__=="__main__": sys.exit(main())
