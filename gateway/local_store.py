"""本地 SQLite 缓冲（断网自治）。

表：
- buffered_readings: 断网期间缓存的传感器原始数据（5 秒一条），
  重连后按 id（=时间顺序）补传，补传成功后删除。
- buffered_alarms: 断网期间发布失败的告警（规则触发与自检告警），
  重连后按 id 补发（带 replayed=true 标记），补发成功后删除。
- control_log: 本地控制日志（规则触发 / 手动控制 / 课前准备），
  与平台侧 control_log 表语义一致，原型只存网关本地。
"""
import json
import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS buffered_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    replayed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS buffered_alarms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    replayed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS control_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    source TEXT NOT NULL,
    rule_id INTEGER,
    device TEXT NOT NULL,
    action TEXT NOT NULL,
    success INTEGER NOT NULL,
    detail TEXT
);
"""


def default_db_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "buffer.db")


class LocalStore:
    def __init__(self, db_path=None):
        self.db_path = db_path or default_db_path()
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self):
        with self._lock:
            self._conn.close()

    # ---- 传感器缓冲 ----
    def buffer_reading(self, payload):
        """缓存一条传感器数据，返回行 id。payload 为 dict。"""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO buffered_readings (ts, payload_json) VALUES (?, ?)",
                (payload.get("ts", ""), json.dumps(payload, ensure_ascii=False)),
            )
            self._conn.commit()
            return cur.lastrowid

    def pending_count(self):
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM buffered_readings WHERE replayed=0"
            ).fetchone()
            return row["n"]

    def pending_readings(self, limit=500):
        """按时间顺序（id 升序）取未补传的缓冲数据。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, payload_json FROM buffered_readings "
                "WHERE replayed=0 ORDER BY id ASC LIMIT ?",
                (limit,),
            ).fetchall()
            return [(r["id"], json.loads(r["payload_json"])) for r in rows]

    def mark_replayed(self, ids):
        """补传成功后删除对应行（清空缓冲）。"""
        if not ids:
            return
        with self._lock:
            self._conn.executemany(
                "DELETE FROM buffered_readings WHERE id=?", [(i,) for i in ids]
            )
            self._conn.commit()

    # ---- 告警缓冲 ----
    def buffer_alarm(self, payload):
        """缓存一条发布失败的告警，返回行 id。payload 为 dict。"""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO buffered_alarms (ts, payload_json) VALUES (?, ?)",
                (payload.get("ts", ""), json.dumps(payload, ensure_ascii=False)),
            )
            self._conn.commit()
            return cur.lastrowid

    def pending_alarm_count(self):
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM buffered_alarms WHERE replayed=0"
            ).fetchone()
            return row["n"]

    def pending_alarms(self, limit=500):
        """按时间顺序（id 升序）取未补发的缓冲告警。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, payload_json FROM buffered_alarms "
                "WHERE replayed=0 ORDER BY id ASC LIMIT ?",
                (limit,),
            ).fetchall()
            return [(r["id"], json.loads(r["payload_json"])) for r in rows]

    def mark_alarms_replayed(self, ids):
        """补发成功后删除对应行（清空缓冲）。"""
        if not ids:
            return
        with self._lock:
            self._conn.executemany(
                "DELETE FROM buffered_alarms WHERE id=?", [(i,) for i in ids]
            )
            self._conn.commit()

    # ---- 控制日志 ----
    def log_control(self, ts, source, rule_id, device, action, success, detail=""):
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO control_log (ts, source, rule_id, device, action, success, detail)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (ts, source, rule_id, device, action, 1 if success else 0, detail),
            )
            self._conn.commit()
            return cur.lastrowid

    def control_log_count(self):
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) AS n FROM control_log").fetchone()["n"]

    def recent_control_log(self, limit=20):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM control_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
