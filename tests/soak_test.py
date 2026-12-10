"""实验四真实长稳/耐久测试（默认有效运行 >3 小时）。

全链路：amqtt broker + FastAPI 后端（隔离 SQLite）+ 真实网关主循环
（传感器模拟、规则引擎、告警、专注度、断网缓冲/补传）+ 驱动端
MQTT 订阅计数、周期 API 探活、手动控制注入、broker 断网/重连注入、
资源采样与分钟级检查点。

断点恢复：状态目录保存 state.json（原子替换）、checkpoints.jsonl、
各子进程日志与隔离数据库。进程被杀或 VM 重启后，用同一 --state-dir
再次运行即可续跑；有效时长只累计检查点确认过的运行段，停机时间
不计入。默认目标 11400 秒（3 小时 10 分），避免恰好卡在 3 小时。

用法：
  python tests/soak_test.py                 # 新建/续跑默认长稳
  python tests/soak_test.py --status        # 只看检查点状态
  python tests/soak_test.py --duration-s 30 --state-dir /tmp/soak-smoke
"""
import argparse
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_STATE = os.path.expanduser(
    "~/workspace/goals/goal-4/hidden_files/exp4-soak")
BROKER_CODE = (
    "import asyncio,sys\n"
    "from amqtt.broker import Broker\n"
    "async def main():\n"
    " b=Broker({'listeners':{'default':{'type':'tcp','bind':'127.0.0.1:'+sys.argv[1]}},"
    "'sys_interval':10,'auth':{'allow-anonymous':True}})\n"
    " await b.start(); print('broker ready',flush=True); await asyncio.Future()\n"
    "asyncio.run(main())\n")
GATEWAY_WRAPPER = r'''
import os, shutil, sys
repo, state, mqtt_port = sys.argv[1], sys.argv[2], int(sys.argv[3])
sys.path.insert(0, repo)
os.chdir(repo)
import gateway.main as gm
home = os.path.join(state, "gateway_home")
os.makedirs(home, exist_ok=True)
for name in ("rules.json", "schedule.json"):
    src = os.path.join(repo, "gateway", name)
    dst = os.path.join(home, name)
    if not os.path.exists(dst):
        shutil.copyfile(src, dst)
gm.BASE_DIR = home
_orig_store = gm.LocalStore
gm.LocalStore = lambda: _orig_store(os.path.join(state, "gateway_buffer.db"))
os.environ["MQTT_HOST"] = "127.0.0.1"
os.environ["MQTT_PORT"] = str(mqtt_port)
gm.setup_logging()
gw = gm.Gateway(scenario="normal", interval=5.0)
def _sig(signum, frame):
    gw.stop_requested = True
signal = __import__("signal")
signal.signal(signal.SIGINT, _sig)
signal.signal(signal.SIGTERM, _sig)
gw.run()
'''


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def atomic_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def http(base, method, path, token=None, body=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload, status = r.read().decode("utf-8", "replace"), r.status
    except urllib.error.HTTPError as e:
        payload, status = e.read().decode("utf-8", "replace"), e.code
    try:
        parsed = json.loads(payload) if payload else None
    except ValueError:
        parsed = None
    return status, parsed, time.perf_counter() - t0


def proc_rss_kb(pid):
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except Exception:
        return None
    return None


def db_stats(platform_db, gateway_db):
    out = {}
    try:
        con = sqlite3.connect(f"file:{platform_db}?mode=ro", uri=True, timeout=5)
        q = lambda sql: con.execute(sql).fetchone()[0]
        out["sensor_minutes"] = q("SELECT COUNT(*) FROM sensor_data")
        out["sensor_samples"] = q("SELECT COALESCE(SUM(sample_count),0) FROM sensor_data")
        out["sensor_replayed"] = q("SELECT COALESCE(SUM(replayed_count),0) FROM sensor_data")
        out["alarms"] = q("SELECT COUNT(*) FROM alarm_record")
        out["control_logs"] = q("SELECT COUNT(*) FROM control_log")
        out["control_pending"] = q("SELECT COUNT(*) FROM control_log WHERE status='pending'")
        out["focus_records"] = q("SELECT COUNT(*) FROM focus_record")
        out["occupancy_records"] = q("SELECT COUNT(*) FROM occupancy_record")
        out["attendance_records"] = q("SELECT COUNT(*) FROM attendance_record")
        con.close()
    except Exception as exc:
        out["platform_db_error"] = repr(exc)
    try:
        con = sqlite3.connect(f"file:{gateway_db}?mode=ro", uri=True, timeout=5)
        out["gateway_buffer_pending"] = con.execute(
            "SELECT COUNT(*) FROM buffered_readings").fetchone()[0]
        out["gateway_alarm_pending"] = con.execute(
            "SELECT COUNT(*) FROM buffered_alarms").fetchone()[0]
        out["gateway_control_logs"] = con.execute(
            "SELECT COUNT(*) FROM control_log").fetchone()[0]
        con.close()
    except Exception as exc:
        out["gateway_db_error"] = repr(exc)
    return out


class Soak:
    def __init__(self, state_dir, duration_s, checkpoint_s=60):
        self.state_dir = os.path.abspath(os.path.expanduser(state_dir))
        self.duration_s = float(duration_s)
        self.checkpoint_s = float(checkpoint_s)
        os.makedirs(self.state_dir, exist_ok=True)
        self.state_path = os.path.join(self.state_dir, "state.json")
        self.checkpoint_path = os.path.join(self.state_dir, "checkpoints.jsonl")
        self.platform_db = os.path.join(self.state_dir, "platform.db")
        self.gateway_db = os.path.join(self.state_dir, "gateway_buffer.db")
        self.procs = {}
        self.logs = {}
        self.stop_requested = False
        self.segment_start_mono = None
        self.segment_start_wall = None
        self.token = None
        self.mqtt_client = None
        self.lock = threading.Lock()
        self.seen_sensor = set()
        self.state = self._load_or_new()

    def _load_or_new(self):
        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                s = json.load(f)
            # 续跑时允许把目标调大，不允许调小到已完成以下
            s["target_s"] = max(float(s.get("target_s", 0)), self.duration_s)
            return s
        return {
            "version": 1, "target_s": self.duration_s,
            "created_at": now_iso(), "accumulated_s": 0.0,
            "segments": [], "http_port": free_port(), "mqtt_port": free_port(),
            "counters": {"api_probes": 0, "api_errors": 0, "api_latency_ms": [],
                         "manual_controls": 0, "manual_control_errors": 0,
                         "mqtt_sensor_messages": 0, "mqtt_sensor_unique": 0,
                         "mqtt_sensor_duplicates": 0, "mqtt_alarms": 0,
                         "mqtt_control_results": 0, "mqtt_focus": 0,
                         "broker_outages": 0, "broker_outage_seconds": 0.0,
                         "checkpoints": 0, "errors": []},
            "outages_done": [], "completed": False, "summary": None,
        }

    @property
    def base(self):
        return f"http://127.0.0.1:{self.state['http_port']}"

    def elapsed(self):
        extra = 0.0
        if self.segment_start_mono is not None:
            extra = time.monotonic() - self.segment_start_mono
        return float(self.state["accumulated_s"]) + extra

    def save(self):
        atomic_json(self.state_path, self.state)

    def spawn(self, name, argv, cwd, env):
        log_path = os.path.join(self.state_dir, name + ".log")
        log = open(log_path, "ab", buffering=0)
        log.write(f"\n[{now_iso()}] spawn {name}: {' '.join(argv)}\n".encode())
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=log,
                                stderr=subprocess.STDOUT, start_new_session=True)
        self.procs[name] = proc
        self.logs[name] = log
        with open(os.path.join(self.state_dir, name + ".pid"), "w") as f:
            f.write(str(proc.pid) + "\n")
        return proc

    def stop_proc(self, name, timeout=8):
        proc = self.procs.get(name)
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    def env(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["TZ"] = "Asia/Shanghai"
        return env

    def start_broker(self):
        self.spawn("broker", [sys.executable, "-c", BROKER_CODE,
                              str(self.state["mqtt_port"])],
                   self.state_dir, self.env())
        self.wait_port(self.state["mqtt_port"], "broker")

    def start_stack(self):
        self.start_broker()
        env = self.env()
        env["DATABASE_URL"] = "sqlite:///" + self.platform_db
        env["MQTT_HOST"] = "127.0.0.1"
        env["MQTT_PORT"] = str(self.state["mqtt_port"])
        self.spawn("backend", [sys.executable, "-m", "uvicorn", "app.main:app",
                               "--host", "127.0.0.1", "--port",
                               str(self.state["http_port"]),
                               "--log-level", "warning"],
                   os.path.join(REPO, "platform"), env)
        self.wait_health()
        wrapper = os.path.join(self.state_dir, "gateway_wrapper.py")
        with open(wrapper, "w", encoding="utf-8") as f:
            f.write(GATEWAY_WRAPPER)
        self.spawn("gateway", [sys.executable, wrapper, REPO, self.state_dir,
                               str(self.state["mqtt_port"])], REPO, env)
        self.start_mqtt_observer()
        self.login()

    def wait_port(self, port, name, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError(f"{name} port {port} not ready")

    def wait_health(self, timeout=40):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            try:
                status, body, _ = http(self.base, "GET", "/api/health", timeout=3)
                last = (status, body)
                if status == 200 and body and body.get("code") == 0 \
                        and body["data"].get("db") == "ok":
                    return
            except Exception as exc:
                last = repr(exc)
            time.sleep(0.25)
        raise RuntimeError(f"health not ready: {last}")

    def login(self):
        status, body, _ = http(self.base, "POST", "/api/auth/login",
                               body={"username": "admin", "password": "admin123"})
        if status != 200 or not body or body.get("code") != 0:
            raise RuntimeError(f"login failed {status} {body}")
        self.token = body["data"]["token"]

    def start_mqtt_observer(self):
        import paho.mqtt.client as mqtt
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                             client_id="exp4-soak-observer",
                             protocol=mqtt.MQTTv311, clean_session=True)
        client.reconnect_delay_set(min_delay=1, max_delay=10)

        def on_connect(c, u, flags, rc, properties=None):
            if rc == 0:
                for topic in ("classroom/101/sensor/data", "classroom/101/alarm",
                              "classroom/101/control/result", "classroom/101/focus"):
                    c.subscribe(topic, qos=1)

        def on_message(c, u, msg):
            try:
                payload = json.loads(msg.payload.decode("utf-8"))
            except Exception:
                return
            with self.lock:
                ctr = self.state["counters"]
                if msg.topic.endswith("sensor/data"):
                    ctr["mqtt_sensor_messages"] += 1
                    key = (payload.get("ts"), payload.get("temperature"),
                           payload.get("co2"), payload.get("occupancy"))
                    if key in self.seen_sensor:
                        ctr["mqtt_sensor_duplicates"] += 1
                    else:
                        self.seen_sensor.add(key)
                        ctr["mqtt_sensor_unique"] += 1
                elif msg.topic.endswith("/alarm"):
                    ctr["mqtt_alarms"] += 1
                elif msg.topic.endswith("control/result"):
                    ctr["mqtt_control_results"] += 1
                elif msg.topic.endswith("/focus"):
                    ctr["mqtt_focus"] += 1

        client.on_connect = on_connect
        client.on_message = on_message
        client.connect_async("127.0.0.1", self.state["mqtt_port"], keepalive=60)
        client.loop_start()
        self.mqtt_client = client

    def api_probe(self):
        paths = ["/api/health", "/api/sensor/latest", "/api/devices",
                 "/api/rules", "/api/alarms", "/api/focus/latest",
                 "/api/occupancy/latest", "/api/control/logs?limit=5"]
        for path in paths:
            try:
                status, body, elapsed = http(
                    self.base, "GET", path,
                    token=None if path == "/api/health" else self.token,
                    timeout=8)
                ok = status == 200 and body is not None and body.get("code") == 0
            except Exception as exc:
                ok, elapsed = False, 0.0
                self.state["counters"]["errors"].append(
                    {"at": now_iso(), "kind": "api_probe", "path": path,
                     "error": repr(exc)})
            ctr = self.state["counters"]
            ctr["api_probes"] += 1
            ctr["api_latency_ms"].append(round(elapsed * 1000, 2))
            if len(ctr["api_latency_ms"]) > 5000:
                ctr["api_latency_ms"] = ctr["api_latency_ms"][-5000:]
            if not ok:
                ctr["api_errors"] += 1

    def manual_control(self, n):
        devices = [("light", "on"), ("fresh_air", "on"), ("ac", "set"),
                   ("projector", "on"), ("light", "off")]
        device, action = devices[n % len(devices)]
        params = {"temperature": 24, "mode": "cool"} if device == "ac" else {}
        try:
            status, body, _ = http(self.base, "POST", "/api/control",
                                   token=self.token,
                                   body={"device": device, "action": action,
                                         "params": params})
            ok = status == 200 and body and body.get("code") == 0
        except Exception as exc:
            ok = False
            self.state["counters"]["errors"].append(
                {"at": now_iso(), "kind": "manual_control", "error": repr(exc)})
        self.state["counters"]["manual_controls"] += 1
        if not ok:
            self.state["counters"]["manual_control_errors"] += 1

    def checkpoint(self, reason="periodic"):
        elapsed = self.elapsed()
        stats = db_stats(self.platform_db, self.gateway_db)
        rss = {name: proc_rss_kb(p.pid) for name, p in self.procs.items()
               if p.poll() is None}
        record = {"at": now_iso(), "reason": reason,
                  "elapsed_s": round(elapsed, 1),
                  "target_s": self.state["target_s"],
                  "counters": {k: v for k, v in self.state["counters"].items()
                               if k not in ("api_latency_ms", "errors")},
                  "api_latency_p95_ms": percentile(
                      self.state["counters"]["api_latency_ms"], 95),
                  "db": stats, "rss_kb": rss,
                  "pids": {n: p.pid for n, p in self.procs.items()}}
        with open(self.checkpoint_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            f.flush(); os.fsync(f.fileno())
        # 只有检查点确认过的时长才计入 accumulated，续跑不虚报
        self.state["accumulated_s"] = elapsed
        self.segment_start_mono = time.monotonic()
        self.state["counters"]["checkpoints"] += 1
        self.state["last_checkpoint"] = record
        self.save()
        print(f"[{record['at']}] checkpoint elapsed={elapsed:.0f}s/"
              f"{self.state['target_s']:.0f}s sensor_samples="
              f"{stats.get('sensor_samples')} api_errors="
              f"{self.state['counters']['api_errors']} rss={rss}", flush=True)
        return record

    def outage_plan(self):
        target = self.state["target_s"]
        if target < 600:  # 短冒烟：中途一次短断网
            return [(target * 0.45, min(8.0, target * 0.2))]
        return [(1200, 120), (4800, 120), (8400, 120)]  # 20/80/140 分钟

    def run_outage(self, idx, seconds):
        print(f"[{now_iso()}] broker outage #{idx} start {seconds}s", flush=True)
        self.stop_proc("broker")
        t0 = time.monotonic()
        end = t0 + seconds
        while time.monotonic() < end and not self.stop_requested:
            time.sleep(min(1.0, end - time.monotonic()))
        self.start_broker()
        actual = time.monotonic() - t0
        ctr = self.state["counters"]
        ctr["broker_outages"] += 1
        ctr["broker_outage_seconds"] += actual
        self.state["outages_done"].append(idx)
        print(f"[{now_iso()}] broker outage #{idx} recovered {actual:.1f}s",
              flush=True)
        self.checkpoint(reason=f"outage-{idx}-recovered")

    def run(self):
        if self.state.get("completed"):
            print(json.dumps(self.state["summary"], ensure_ascii=False, indent=2))
            return 0
        segment = {"started_at": now_iso(), "ended_at": None,
                   "start_accumulated_s": self.state["accumulated_s"]}
        self.state["segments"].append(segment)
        self.save()
        self.start_stack()
        self.segment_start_mono = time.monotonic()
        self.segment_start_wall = segment["started_at"]
        self.checkpoint(reason="segment-start")
        last_probe = time.monotonic() - 31
        last_control = time.monotonic() - 601
        last_checkpoint = time.monotonic()
        control_n = 0
        try:
            while not self.stop_requested:
                elapsed = self.elapsed()
                if elapsed >= self.state["target_s"]:
                    break
                for idx, (at_s, secs) in enumerate(self.outage_plan()):
                    if idx not in self.state["outages_done"] and elapsed >= at_s:
                        self.run_outage(idx, secs)
                        last_probe = last_control = time.monotonic()
                        break
                now = time.monotonic()
                if now - last_probe >= 30:
                    self.api_probe(); last_probe = now
                if now - last_control >= 600:
                    self.manual_control(control_n); control_n += 1
                    last_control = now
                if now - last_checkpoint >= self.checkpoint_s:
                    self.checkpoint(); last_checkpoint = now
                # 子进程意外退出：记录并尝试重启 broker/backend/gateway
                for name in ("broker", "backend", "gateway"):
                    proc = self.procs.get(name)
                    if proc is not None and proc.poll() is not None:
                        self.state["counters"]["errors"].append(
                            {"at": now_iso(), "kind": "proc_exit", "name": name,
                             "returncode": proc.returncode})
                        print(f"[{now_iso()}] {name} exited rc={proc.returncode}, restarting",
                              flush=True)
                        if name == "broker":
                            self.start_broker()
                        elif name == "backend":
                            env = self.env()
                            env["DATABASE_URL"] = "sqlite:///" + self.platform_db
                            env["MQTT_HOST"] = "127.0.0.1"
                            env["MQTT_PORT"] = str(self.state["mqtt_port"])
                            self.spawn("backend", [sys.executable, "-m", "uvicorn",
                                       "app.main:app", "--host", "127.0.0.1",
                                       "--port", str(self.state["http_port"]),
                                       "--log-level", "warning"],
                                       os.path.join(REPO, "platform"), env)
                            self.wait_health(); self.login()
                        else:
                            env = self.env()
                            wrapper = os.path.join(self.state_dir, "gateway_wrapper.py")
                            self.spawn("gateway", [sys.executable, wrapper, REPO,
                                       self.state_dir, str(self.state["mqtt_port"])],
                                       REPO, env)
                        self.checkpoint(reason=f"{name}-restarted")
                time.sleep(1.0)
        finally:
            # 给补传/入库留收尾时间，再做最终检查点
            if self.elapsed() >= self.state["target_s"]:
                time.sleep(15)
            segment["ended_at"] = now_iso()
            self.checkpoint(reason="segment-end")
            self.shutdown_stack()
        if self.elapsed() >= self.state["target_s"]:
            return self.finalize()
        print(f"interrupted at {self.elapsed():.0f}s; rerun same state-dir to resume",
              flush=True)
        return 2

    def shutdown_stack(self):
        if self.mqtt_client is not None:
            try:
                self.mqtt_client.disconnect(); self.mqtt_client.loop_stop()
            except Exception:
                pass
        for name in ("gateway", "backend", "broker"):
            self.stop_proc(name)
        for log in self.logs.values():
            try: log.close()
            except Exception: pass

    def finalize(self):
        stats = db_stats(self.platform_db, self.gateway_db)
        ctr = self.state["counters"]
        expected_min = int(self.state["target_s"] // 5 * 0.90)
        summary = {
            "completed_at": now_iso(),
            "created_at": self.state["created_at"],
            "segments": self.state["segments"],
            "target_s": self.state["target_s"],
            "effective_duration_s": round(float(self.state["accumulated_s"]), 1),
            "effective_duration_h": round(float(self.state["accumulated_s"]) / 3600, 3),
            "counters": {k: v for k, v in ctr.items() if k != "api_latency_ms"},
            "api_latency_p50_ms": percentile(ctr["api_latency_ms"], 50),
            "api_latency_p95_ms": percentile(ctr["api_latency_ms"], 95),
            "db": stats,
            "expected_sensor_samples_min": expected_min,
            "sensor_samples": stats.get("sensor_samples", 0),
            "sensor_lost_estimate": max(0, expected_min - stats.get("sensor_samples", 0)),
            "passed": bool(stats.get("sensor_samples", 0) >= expected_min
                           and ctr["api_errors"] == 0
                           and stats.get("gateway_buffer_pending", 1) == 0),
        }
        self.state["completed"] = True
        self.state["summary"] = summary
        self.save()
        atomic_json(os.path.join(self.state_dir, "summary.json"), summary)
        with open(os.path.join(self.state_dir, "summary.md"), "w", encoding="utf-8") as f:
            f.write("# 实验四长稳测试结果\n\n")
            f.write(f"- 有效运行时长：{summary['effective_duration_s']} 秒"
                    f"（{summary['effective_duration_h']} 小时）\n")
            f.write(f"- 传感器样本（DB 聚合计数）：{summary['sensor_samples']}\n")
            f.write(f"- 补传样本：{stats.get('sensor_replayed')}\n")
            f.write(f"- API 探活：{ctr['api_probes']} 次，错误 {ctr['api_errors']} 次\n")
            f.write(f"- broker 断网注入：{ctr['broker_outages']} 次，"
                    f"合计 {ctr['broker_outage_seconds']:.0f} 秒\n")
            f.write(f"- 结论：{'PASS' if summary['passed'] else 'FAIL'}\n")
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        return 0 if summary["passed"] else 1


def percentile(values, pct):
    if not values:
        return None
    vals = sorted(values)
    idx = min(len(vals) - 1, int(round((pct / 100) * (len(vals) - 1))))
    return vals[idx]


def main():
    ap = argparse.ArgumentParser(description="实验四真实长稳测试（默认 >3 小时）")
    ap.add_argument("--duration-s", type=float, default=11400,
                    help="有效运行时长目标，默认 11400 秒（3 小时 10 分）")
    ap.add_argument("--state-dir", default=DEFAULT_STATE)
    ap.add_argument("--checkpoint-s", type=float, default=60)
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()
    soak = Soak(args.state_dir, args.duration_s, args.checkpoint_s)
    if args.status:
        print(json.dumps({"state_dir": soak.state_dir,
                          "accumulated_s": soak.state["accumulated_s"],
                          "target_s": soak.state["target_s"],
                          "completed": soak.state["completed"],
                          "last_checkpoint": soak.state.get("last_checkpoint")},
                         ensure_ascii=False, indent=2))
        return 0
    def _sig(signum, frame):
        soak.stop_requested = True
    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    with open(os.path.join(soak.state_dir, "soak.pid"), "w") as f:
        f.write(str(os.getpid()) + "\n")
    return soak.run()


if __name__ == "__main__":
    sys.exit(main())
