"""测试基础设施：隔离的临时 SQLite + 随机端口 uvicorn + 随机端口 amqtt broker。

隔离原则（实验四自动化测试）：
- 数据库走 DATABASE_URL 指向临时目录，绝不碰 platform/data、gateway/data；
- HTTP 与 MQTT 都绑 127.0.0.1 随机空闲端口，不占 8000/18883；
- 子进程 PYTHONDONTWRITEBYTECODE=1，不在源码树里留 __pycache__；
- 退出时终止子进程并删除临时目录。
只用标准库 + venv 里已有的 uvicorn/amqtt（venv 无 httpx/pytest，故不用 TestClient）。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLATFORM = os.path.join(REPO, "platform")

_BROKER_CODE = (
    "import asyncio, sys\n"
    "from amqtt.broker import Broker\n"
    "async def main():\n"
    "    b = Broker({'listeners': {'default': {'type': 'tcp',"
    " 'bind': '127.0.0.1:' + sys.argv[1]}},"
    " 'sys_interval': 10, 'auth': {'allow-anonymous': True}})\n"
    "    await b.start()\n"
    "    print('broker ready', flush=True)\n"
    "    await asyncio.Future()\n"
    "asyncio.run(main())\n"
)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(base, method, path, token=None, body=None, raw=None, headers=None, timeout=10):
    """返回 (status, parsed_json_or_None, elapsed_s)。"""
    data = raw
    if data is None and body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        payload = e.read().decode("utf-8", "replace")
        status = e.code
    elapsed = time.perf_counter() - t0
    try:
        parsed = json.loads(payload) if payload else None
    except ValueError:
        parsed = None
    return status, parsed, elapsed


class IsolatedStack:
    """临时 DB + 隔离 broker + 隔离 uvicorn。作上下文管理器使用。"""

    def __init__(self):
        self.tmp = None
        self.db_path = None
        self.http_port = None
        self.mqtt_port = None
        self.base = None
        self._procs = []
        self._logs = []

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="smart-classroom-tests-")
        self.db_path = os.path.join(self.tmp, "test.db")
        self.http_port = free_port()
        self.mqtt_port = free_port()
        self.base = f"http://127.0.0.1:{self.http_port}"
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # broker 先起，后端 startup 时连它（publish 才不会等 5 秒超时）
        self._spawn([sys.executable, "-c", _BROKER_CODE, str(self.mqtt_port)],
                    cwd=self.tmp, env=env, name="broker")
        self._wait_port(self.mqtt_port, "broker")
        env["DATABASE_URL"] = "sqlite:///" + self.db_path
        env["MQTT_HOST"] = "127.0.0.1"
        env["MQTT_PORT"] = str(self.mqtt_port)
        self._spawn([sys.executable, "-m", "uvicorn", "app.main:app",
                     "--host", "127.0.0.1", "--port", str(self.http_port),
                     "--log-level", "warning"],
                    cwd=PLATFORM, env=env, name="uvicorn")
        self._wait_health()
        return self

    def _spawn(self, argv, cwd, env, name):
        log = open(os.path.join(self.tmp, name + ".log"), "wb")
        self._logs.append(log)
        proc = subprocess.Popen(argv, cwd=cwd, env=env,
                                stdout=log, stderr=subprocess.STDOUT)
        self._procs.append(proc)
        return proc

    def _wait_port(self, port, name, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if any(p.poll() is not None for p in self._procs):
                raise RuntimeError(f"{name} 子进程提前退出，日志在 {self.tmp}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError(f"{name} 端口 {port} {timeout}s 内未就绪")

    def _wait_health(self, timeout=30):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            if any(p.poll() is not None for p in self._procs):
                raise RuntimeError(f"后端子进程提前退出，日志在 {self.tmp}")
            try:
                status, body, _ = http(self.base, "GET", "/api/health", timeout=2)
                last = (status, body)
                if status == 200 and body and body.get("code") == 0 \
                        and body["data"].get("db") == "ok":
                    return
            except Exception as exc:  # 连接被拒等，继续等
                last = repr(exc)
            time.sleep(0.2)
        raise RuntimeError(f"/api/health {timeout}s 内未就绪，最后结果：{last}")

    def request(self, method, path, token=None, body=None, **kw):
        return http(self.base, method, path, token=token, body=body, **kw)

    def login(self, username, password):
        status, body, _ = self.request(
            "POST", "/api/auth/login",
            body={"username": username, "password": password})
        assert status == 200 and body and body.get("code") == 0, (status, body)
        return body["data"]["token"]

    def __exit__(self, *exc):
        for proc in reversed(self._procs):
            if proc.poll() is None:
                proc.terminate()
        for proc in reversed(self._procs):
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        for log in self._logs:
            log.close()
        if self.tmp and os.path.isdir(self.tmp):
            import shutil
            shutil.rmtree(self.tmp, ignore_errors=True)
        return False
