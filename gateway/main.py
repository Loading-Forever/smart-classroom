"""网关入口：启动各模块，处理信号优雅退出。

启动：
    cd ~/workspace/projects/smart-classroom
    ~/workspace/.venvs/smart-classroom/bin/python scripts/run_broker.py  # 另开终端
    ~/workspace/.venvs/smart-classroom/bin/python -m gateway.main [--scenario co2-high] [--duration 60]

主循环（每 5 秒）：
  传感器模拟 -> 规则引擎评估（本地跑，不依赖 broker）
  -> 触发动作经 device_control 执行、写 control_log、发 control/result 与 alarm
  -> 传感器数据发 MQTT；发不出去（断网）则写入 buffer.db
  -> 课前准备调度、考勤模拟、入站命令处理、断网补传、离线日志

断网自治：MQTT 断线时采集与规则继续本地跑；日志每 30 秒打印一次
“离线运行中，已缓冲 N 条”；重连成功后按时间顺序补传（replayed=true），
补传完清空缓冲。
"""
import argparse
import json
import logging
import os
import signal
import time
from datetime import datetime

try:
    from .beijing_time import now_beijing, now_beijing_iso
    from .device_control import DeviceControl
    from .face_match import AttendanceSimulator
    from .focus_sim import FocusSim
    from .local_store import LocalStore
    from .mqtt_client import (
        GatewayMQTT, TOPIC_ALARM, TOPIC_CONTROL_CMD, TOPIC_CONTROL_RESULT,
        TOPIC_FOCUS, TOPIC_RULE_CONFIG, TOPIC_SENSOR_DATA,
        TOPIC_SENSOR_OVERRIDE,
    )
    from .pre_scheduler import PREP_ACTIONS, check_due, load_schedule, prep_minutes
    from .rule_engine import RuleEngine
    from .self_check import run_self_check
    from .sensor_sim import SensorSim
except ImportError:  # 直接 python gateway/main.py 运行时
    from beijing_time import now_beijing, now_beijing_iso
    from device_control import DeviceControl
    from face_match import AttendanceSimulator
    from focus_sim import FocusSim
    from local_store import LocalStore
    from mqtt_client import (
        GatewayMQTT, TOPIC_ALARM, TOPIC_CONTROL_CMD, TOPIC_CONTROL_RESULT,
        TOPIC_FOCUS, TOPIC_RULE_CONFIG, TOPIC_SENSOR_DATA,
        TOPIC_SENSOR_OVERRIDE,
    )
    from pre_scheduler import PREP_ACTIONS, check_due, load_schedule, prep_minutes
    from rule_engine import RuleEngine
    from self_check import run_self_check
    from sensor_sim import SensorSim

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger("gateway.main")


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _now_iso():
    return now_beijing_iso()


class Gateway:
    def __init__(self, scenario=None, interval=5.0, enable_prep=True, enable_attendance=True):
        self.interval = interval
        self.store = LocalStore()
        self.devices = DeviceControl()
        self.rules = RuleEngine(os.path.join(BASE_DIR, "rules.json"))
        self.mqtt = GatewayMQTT(
            host=os.environ.get("MQTT_HOST", "127.0.0.1"),
            port=int(os.environ.get("MQTT_PORT", "18883")),
        )
        self.sim = SensorSim(scenario)
        self.focus = FocusSim()
        self._last_reading_at = None
        self.enable_prep = enable_prep
        self.enable_attendance = enable_attendance
        self.classes = []
        self.prepared = set()
        self.prep_min = prep_minutes()
        try:
            self.classes = load_schedule(os.path.join(BASE_DIR, "schedule.json"))
        except Exception as exc:
            log.warning("课表加载失败（课前准备与考勤模拟停用）: %s", exc)
            self.enable_prep = False
            self.enable_attendance = False
        self.attendance = AttendanceSimulator(self.mqtt, self.classes)
        self.stop_requested = False
        self._was_connected = False
        self._last_offline_log = 0.0

    # ---- 动作执行（规则 / 手动 / 课前准备共用） ----
    def _execute_actions(self, actions, source, rule_id=None):
        ts = _now_iso()
        for act in actions:
            device, action = act["device"], act["action"]
            params = act.get("params", {})
            ok, result = self.devices.execute(device, action, params)
            detail = json.dumps(result, ensure_ascii=False)
            self.store.log_control(ts, source, rule_id, device, action, ok, detail)
            log.info("执行动作 source=%s rule=%s %s %s -> %s",
                     source, rule_id, device, action, "成功" if ok else f"失败 {result}")
            payload = {"device": device, "action": action, "success": ok,
                       "source": source, "rule_id": rule_id, "ts": ts}
            if not self.mqtt.publish(TOPIC_CONTROL_RESULT, payload):
                log.warning("control/result 发送失败（离线）：%s", payload)

    def _handle_rule_events(self, events):
        for ev in events:
            rule = ev["rule"]
            if ev.get("kind") == "reset":
                # 复位动作：把执行器带回待机态（如 CO2 回落到 <=950 关新风），不发告警
                self._execute_actions(ev.get("actions") or [],
                                      source="rule_reset", rule_id=rule.get("id"))
                log.info("规则复位动作已执行：R%s %s（value=%s）",
                         rule.get("id"), rule.get("name"), ev.get("value"))
                continue
            self._execute_actions(ev["actions"], source="rule", rule_id=rule.get("id"))
            alarm = RuleEngine.format_alarm(ev["alarm"], ev["value"])
            if alarm:
                alarm["ts"] = _now_iso()
                if self.mqtt.publish(TOPIC_ALARM, alarm):
                    log.info("告警已发布：%s", alarm)
                else:
                    row_id = self.store.buffer_alarm(alarm)
                    log.warning("告警发送失败（离线），已写入告警缓冲（id=%d，共 %d 条）：%s",
                                row_id, self.store.pending_alarm_count(), alarm)

    def _immediate_evaluate(self, reading=None):
        """用当前模拟状态立刻跑一次规则并上报，不等下一个采集周期。

        演示手动调节（sensor/override）后调用：设定值当场触发规则、动作立刻
        下发，看板 1 秒内看到执行器变化。只读当前状态做快照，不推进模拟时间，
        也不消耗随机数，因此不会打乱后续演化；下一帧仍按原节奏采集。
        """
        reading = reading or self.sim.snapshot_reading()
        try:
            reading_ts = datetime.fromisoformat(reading["ts"]).timestamp()
        except Exception:
            reading_ts = time.time()
        events = self.rules.evaluate(reading, now=reading_ts)
        if events:
            self._handle_rule_events(events)
        if not self.mqtt.publish(TOPIC_SENSOR_DATA, reading):
            row_id = self.store.buffer_reading(reading)
            log.warning("即时读数发布失败，已写入本地缓冲（id=%d）", row_id)
        return reading

    def _idle(self, seconds):
        """帧间等待时保持敏感：每 0.1 秒收一次入站命令，不必等满一个周期。

        手动控制与演示设定因此几乎立即生效（原先最多要等 5 秒一个采集周期）。
        设定类命令会在 _drain_inbound 里直接做一次即时评估，见 _immediate_evaluate。
        """
        end = time.monotonic() + seconds
        while not self.stop_requested:
            remain = end - time.monotonic()
            if remain <= 0:
                return
            self._drain_inbound()
            time.sleep(min(0.1, remain))

    # ---- 入站命令（control/cmd、rule/config）----
    @staticmethod
    def _valid_rules(rules):
        """下发规则结构校验：任一条畸形则整包拒绝，绝不覆盖 rules.json
        （坏文件会让网关重启后也加载失败）。"""
        if not isinstance(rules, list):
            return False
        for rule in rules:
            if not isinstance(rule, dict) \
                    or not isinstance(rule.get("id"), int) \
                    or isinstance(rule.get("id"), bool) \
                    or not isinstance(rule.get("conditions"), list) \
                    or not isinstance(rule.get("actions"), list):
                return False
            for cond in rule["conditions"]:
                if not isinstance(cond, dict) \
                        or not isinstance(cond.get("metric"), str) \
                        or cond.get("operator") not in \
                        (">", "<", ">=", "<=", "==", "!=") \
                        or "value" not in cond:
                    return False
            for act in rule["actions"]:
                if not isinstance(act, dict) \
                        or not isinstance(act.get("device"), str) \
                        or act.get("action") not in ("on", "off", "set") \
                        or not isinstance(act.get("params") or {}, dict):
                    return False
        return True

    def _drain_inbound(self):
        while True:
            try:
                topic, payload = self.mqtt.inbound.get_nowait()
            except Exception:
                return
            try:
                if not isinstance(payload, dict):
                    log.warning("入站消息非对象，已忽略 %s: %r", topic, payload)
                elif topic == TOPIC_CONTROL_CMD:
                    device, action = payload.get("device"), payload.get("action")
                    params = payload.get("params", {})
                    if not isinstance(device, str) or not device \
                            or action not in ("on", "off", "set") \
                            or not isinstance(params, dict):
                        log.warning("control/cmd 字段非法，已忽略：%r", payload)
                        continue
                    log.info("收到手动控制命令：%s %s %s", device, action, params)
                    self._execute_actions(
                        [{"device": device, "action": action, "params": params}],
                        source="manual", rule_id=payload.get("rule_id"))
                elif topic == TOPIC_SENSOR_OVERRIDE:
                    metric = payload.get("metric")
                    try:
                        if payload.get("reset") is True:
                            reset = self.sim.reset_override(metric)
                            log.info("传感器恢复自动模拟：%s", reset)
                        elif payload.get("reset") in (None, False) and "value" in payload:
                            value = self.sim.apply_override(metric, payload.get("value"))
                            # 用设定后的即时快照判断“该触发还是该复位”：
                            # 超标→立刻开；回落→立刻关；保持带内→不动。
                            snap = self.sim.snapshot_reading()
                            reset_rules = self.rules.reset_for_metric(metric, reading=snap)
                            log.info("传感器手动设定：%s=%s，相关规则重新评估 %s",
                                     metric, value, reset_rules)
                            # 关键：设定后立刻评估一次，规则命中即当场改执行器状态，
                            # 不等下一个采集周期（原先最多延迟一个 interval）。
                            self._immediate_evaluate(reading=snap)
                        else:
                            log.warning("sensor/override 字段非法，已忽略：%r", payload)
                    except (TypeError, ValueError) as exc:
                        log.warning("sensor/override 校验失败，已忽略：%s；%r", exc, payload)
                elif topic == TOPIC_RULE_CONFIG:
                    rules = payload.get("rules")
                    if self._valid_rules(rules):
                        path = os.path.join(BASE_DIR, "rules.json")
                        tmp_path = path + ".tmp"
                        with open(tmp_path, "w", encoding="utf-8") as f:
                            json.dump({"rules": rules}, f,
                                      ensure_ascii=False, indent=2)
                        os.replace(tmp_path, path)  # 原子替换，防写一半崩溃
                        self.rules.reload()
                        log.info("规则已更新：收到 rule/config，共 %d 条，已覆盖 rules.json", len(rules))
                    else:
                        log.warning("rule/config 规则结构非法，已忽略（不覆盖 rules.json）")
            except Exception:
                # 单条坏入站消息不能杀掉网关主循环
                log.exception("入站消息处理异常 %s: %r", topic, payload)

    def _replay_alarms(self):
        """补发缓冲的告警（带 replayed=true 标记），发不出去就留待下次重连。
        按批循环直到清空：只补一批会让 >500 条的尾巴滞留到下次重连。"""
        total_ok = 0
        while True:
            pending = self.store.pending_alarms(limit=500)
            if not pending:
                break
            ok_ids, fail = [], False
            for row_id, payload in pending:
                payload = dict(payload)
                payload["replayed"] = True
                if self.mqtt.publish(TOPIC_ALARM, payload):
                    ok_ids.append(row_id)
                else:
                    fail = True
                    break
            if ok_ids:
                self.store.mark_alarms_replayed(ok_ids)
                total_ok += len(ok_ids)
            if fail:
                log.warning("告警补发中断（再次断线），剩余 %d 条待下次重连",
                            self.store.pending_alarm_count())
                break
        if total_ok:
            log.info("断网补发告警完成：已补发 %d 条（replayed=true），剩余缓冲 %d 条",
                     total_ok, self.store.pending_alarm_count())

    # ---- 断网补传 ----
    def _replay_buffer(self):
        """按批循环补传直到清空（只补一批会让 >500 条尾巴滞留到下次重连）；
        中途断线则已发部分落账、剩余留待下次，不重复不丢失。"""
        total_ok = 0
        while True:
            pending = self.store.pending_readings(limit=500)
            if not pending:
                break
            ok_ids, fail = [], False
            for row_id, payload in pending:
                payload = dict(payload)
                payload["replayed"] = True
                if self.mqtt.publish(TOPIC_SENSOR_DATA, payload):
                    ok_ids.append(row_id)
                else:
                    fail = True
                    break  # 又断了，剩下留待下次重连
            if ok_ids:
                self.store.mark_replayed(ok_ids)
                total_ok += len(ok_ids)
            if fail:
                log.warning("补传中断（再次断线），剩余 %d 条待下次重连",
                            self.store.pending_count())
                break
        if total_ok:
            log.info("断网补传完成：已补传 %d 条（replayed=true），剩余缓冲 %d 条",
                     total_ok, self.store.pending_count())

    # ---- 主循环 ----
    def run(self, duration_s=0):
        self.mqtt.start()
        log.info("网关启动：教室 101，场景=%s，采集周期=%s 秒，课前准备提前 %s 分钟",
                 self.sim.scenario, self.interval, self.prep_min)
        # 启动时先等 MQTT 连上（最多 10 秒）：connect_async 是异步的，
        # 不等就直接采第一条，会导致首条规则触发的 control/result 因未连接
        # 而发不出去（实测 T3：R2 首 tick 触发时连接尚未建立）。
        # 超时仍未连上则直接进入离线运行（采集与规则继续本地跑）。
        for _ in range(50):
            if self.mqtt.is_connected():
                break
            time.sleep(0.2)
        if self.mqtt.is_connected():
            log.info("MQTT 初始连接已建立，开始采集")
        else:
            log.warning("MQTT 初始连接超时（broker 未启动），进入离线运行模式")
        start = time.monotonic()
        try:
            while not self.stop_requested:
                tick_start = time.monotonic()
                connected = self.mqtt.is_connected()

                # 重连成功：补传缓冲
                if connected and not self._was_connected and (
                        self.store.pending_count() > 0 or self.store.pending_alarm_count() > 0):
                    log.info("MQTT 重连成功，开始补传缓冲数据（传感器 %d 条、告警 %d 条）",
                             self.store.pending_count(), self.store.pending_alarm_count())
                    self._replay_buffer()
                    self._replay_alarms()
                self._was_connected = connected

                # 离线日志：每 30 秒一次
                if not connected and tick_start - self._last_offline_log >= 30:
                    self._last_offline_log = tick_start
                    log.warning("离线运行中，已缓冲 %d 条；采集与规则引擎继续本地运行",
                                self.store.pending_count())

                # 0) 先处理入站命令，手动设定能进入本帧读数
                self._drain_inbound()
                # 1) 采集
                reading = self.sim.next_reading(interval_s=self.interval, devices=self.devices.snapshot())
                self._last_reading_at = now_beijing()
                # 2) 规则引擎（本地跑，不依赖 broker）；
                #    duration 计时用数据自带时间戳，不用网关处理时钟
                try:
                    reading_ts = datetime.fromisoformat(reading["ts"]).timestamp()
                except Exception:
                    reading_ts = time.time()
                events = self.rules.evaluate(reading, now=reading_ts)
                if events:
                    self._handle_rule_events(events)
                # 3) 上报传感器数据；发不出去则本地缓冲
                if self.mqtt.publish(TOPIC_SENSOR_DATA, reading):
                    log.info("传感器数据已发布：T=%s℃ H=%s%% L=%slux CO2=%sppm 人数=%s 烟雾=%s",
                             reading["temperature"], reading["humidity"], reading["light"],
                             reading["co2"], reading["occupancy"], reading["smoke"])
                else:
                    row_id = self.store.buffer_reading(reading)
                    log.warning("传感器数据发布失败，已写入本地缓冲（id=%d，共 %d 条）",
                                row_id, self.store.pending_count())

                # 3.5) 专注度模拟分：每 1 分钟（12 条读数）发布一次
                focus_event = self.focus.tick(reading["occupancy"], reading.get("ts"))
                if focus_event:
                    if self.mqtt.publish(TOPIC_FOCUS, focus_event):
                        log.info("专注度模拟分已发布：%s（依据 %s，人数变化 %d 次）",
                                 focus_event["focus_score"], focus_event["basis"],
                                 focus_event["changes"])
                    else:
                        log.warning("专注度模拟分发送失败（离线）")

                # 4) 课前准备调度
                if self.enable_prep:
                    now = now_beijing()
                    for cls in check_due(self.classes, now, self.prep_min, self.prepared):
                        check = run_self_check(self.mqtt.is_connected(),
                                               self._last_reading_at,
                                               len(self.rules.rules),
                                               self.devices.snapshot())
                        ts = _now_iso()
                        self.store.log_control(ts, "selfcheck", None, "selfcheck", "check",
                                               check["ok"],
                                               json.dumps(check, ensure_ascii=False))
                        if check["ok"]:
                            log.info("课前自检通过：MQTT 连通、传感器数据流正常、规则 %d 条已加载、"
                                     "5 个执行器就绪", len(self.rules.rules))
                        else:
                            log.warning("课前自检发现问题：%s", "；".join(check["issues"]))
                            _sc_alarm = {
                                "room": "101", "level": "warning", "type": "selfcheck",
                                "message": "课前自检发现问题：" + "；".join(check["issues"]),
                                "ts": ts}
                            if not self.mqtt.publish(TOPIC_ALARM, _sc_alarm):
                                self.store.buffer_alarm(_sc_alarm)
                                log.warning("自检告警发送失败（离线），已写入告警缓冲")
                        self._execute_actions(PREP_ACTIONS, source="prep", rule_id=None)
                        log.info("课前准备完成：%s《%s》投影/灯光/空调 24℃/新风已就绪",
                                 cls["start"], cls.get("course", ""))
                # 5) 考勤模拟
                if self.enable_attendance:
                    self.attendance.tick()
                # 6) 入站命令
                self._drain_inbound()

                if duration_s and time.monotonic() - start >= duration_s:
                    log.info("达到设定运行时长 %s 秒，正常退出", duration_s)
                    break
                elapsed = time.monotonic() - tick_start
                # 帧间不整段睡死：切片等待并在等待中处理入站命令，
                # 手动控制/演示设定因此能在 100ms 级别生效，而不是等满一个周期。
                self._idle(max(0.0, self.interval - elapsed))
        finally:
            self.shutdown()

    def shutdown(self):
        log.info("网关正在关闭…执行器状态：%s", self.devices.snapshot())
        try:
            self.mqtt.stop()
        except Exception:
            pass
        try:
            self.store.close()
        except Exception:
            pass
        log.info("网关已退出")


def main():
    setup_logging()
    parser = argparse.ArgumentParser(description="智慧教室 101 网关")
    parser.add_argument("--scenario", default=None,
                        help="场景：normal/co2-high/light-low/smoke/empty（默认读 SCENARIO 环境变量）")
    parser.add_argument("--interval", type=float, default=5.0, help="采集周期（秒），默认 5")
    parser.add_argument("--duration", type=float, default=0,
                        help="运行时长（秒），0=一直运行；测试用，如 60")
    parser.add_argument("--no-prep", action="store_true", help="关闭课前准备调度器")
    parser.add_argument("--no-attendance", action="store_true", help="关闭考勤模拟")
    args = parser.parse_args()

    gateway = Gateway(scenario=args.scenario, interval=args.interval,
                      enable_prep=not args.no_prep,
                      enable_attendance=not args.no_attendance)

    def _on_signal(signum, frame):
        log.info("收到信号 %s，优雅退出…", signum)
        gateway.stop_requested = True

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)
    gateway.run(duration_s=args.duration)


if __name__ == "__main__":
    main()
