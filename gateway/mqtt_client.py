"""paho-mqtt 封装（网关 <-> Broker）。

- 连接 127.0.0.1:18883（amqtt，匿名），MQTT v3.1.1。
- 断线重连：reconnect_delay_set(min_delay=1, max_delay=30)，
  loop_start() 后台线程自动重连；on_disconnect 只记日志，绝不退出进程。
- on_connect 里重新订阅 control/cmd、rule/config 与 sensor/override（paho 2.x 重连后
  订阅不会自动恢复，必须显式重订阅）。
- 入站消息先进队列（queue.Queue），由 main.py 主线程统一处理，
  避免在 paho 回调线程里直接碰规则引擎 / SQLite。
- publish()：未连接直接返回 False（调用方走本地缓冲）；
  已连接时用 wait_for_publish() 确认入队/送达，失败返回 False，
  避免“假成功”导致缓冲数据被误标已补传。
"""
import json
import logging
import queue
import threading

import paho.mqtt.client as mqtt

log = logging.getLogger("gateway.mqtt")

TOPIC_SENSOR_DATA = "classroom/101/sensor/data"
TOPIC_CONTROL_CMD = "classroom/101/control/cmd"
TOPIC_CONTROL_RESULT = "classroom/101/control/result"
TOPIC_RULE_CONFIG = "classroom/101/rule/config"
TOPIC_ALARM = "classroom/101/alarm"
TOPIC_ATTENDANCE = "classroom/101/attendance"
TOPIC_OCCUPANCY = "classroom/101/occupancy"
TOPIC_FOCUS = "classroom/101/focus"
TOPIC_SENSOR_OVERRIDE = "classroom/101/sensor/override"

SUBSCRIBE_TOPICS = [TOPIC_CONTROL_CMD, TOPIC_RULE_CONFIG, TOPIC_SENSOR_OVERRIDE]


class GatewayMQTT:
    def __init__(self, host="127.0.0.1", port=18883, client_id="gateway-101"):
        self.host = host
        self.port = port
        self.inbound = queue.Queue()  # (topic, payload_dict)
        self._connected = False
        self._lock = threading.Lock()
        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
            clean_session=True,
        )
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self._loop_started = False

    # ---- 连接 ----
    def start(self):
        """启动后台网络线程并异步连接；broker 未启动时 loop 会自动重试。"""
        if not self._loop_started:
            self.client.loop_start()
            self._loop_started = True
        try:
            self.client.connect_async(self.host, self.port, keepalive=60)
        except Exception as exc:  # 首次连接失败也不退出，靠 loop 重试
            log.warning("MQTT 首次连接失败（将自动重试）: %s", exc)

    def stop(self):
        try:
            self.client.disconnect()
        except Exception:
            pass
        if self._loop_started:
            self.client.loop_stop()
            self._loop_started = False

    def is_connected(self):
        with self._lock:
            return self._connected

    # ---- 回调（paho 线程）----
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            with self._lock:
                self._connected = True
            log.info("MQTT 已连接 %s:%s", self.host, self.port)
            for topic in SUBSCRIBE_TOPICS:
                client.subscribe(topic, qos=1)
                log.info("已订阅 %s", topic)
        else:
            log.warning("MQTT 连接被拒 reason_code=%s", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        # 绝不退出进程：paho loop 线程会按指数退避自动重连。
        with self._lock:
            self._connected = False
        log.warning("MQTT 断开连接 reason_code=%s，本地采集与规则引擎继续运行，"
                    "将自动重连（指数退避 1~30 秒）", reason_code)

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception as exc:
            log.warning("收到无法解析的消息 %s: %s", msg.topic, exc)
            return
        if not isinstance(payload, dict):
            log.warning("收到非 JSON 对象消息，丢弃 %s: %r",
                        msg.topic, msg.payload[:200])
            return
        log.info("收到 %s: %s", msg.topic, payload)
        self.inbound.put((msg.topic, payload))

    # ---- 发布 ----
    def publish(self, topic, payload, qos=1, timeout=2.0):
        """发布一条消息。成功返回 True；未连接或发送失败返回 False。"""
        if not self.is_connected():
            return False
        data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        try:
            info = self.client.publish(topic, data, qos=qos)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                return False
            info.wait_for_publish(timeout=timeout)
            return info.is_published()
        except Exception as exc:
            log.warning("发布失败 %s: %s", topic, exc)
            return False
