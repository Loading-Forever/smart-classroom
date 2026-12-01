"""执行器状态机（模拟）。

维护 light / ac / fresh_air / projector / curtain 的开关与目标值。
真实部署时这里改为调用执行器驱动 / 继电器接口；原型只维护内存状态
并返回执行结果，由调用方发 control/result、写 control_log。
"""
import copy

DEVICES = ("light", "ac", "fresh_air", "projector", "curtain")


class DeviceControl:
    def __init__(self):
        # 初始状态：全部关闭；空调目标温度默认 24℃（未开启时仅作设定值）
        self._state = {
            "light": {"state": "off", "brightness": 100},
            "ac": {"state": "off", "mode": None, "temperature": 24},
            "fresh_air": {"state": "off"},
            "projector": {"state": "off"},
            "curtain": {"state": "off"},  # off=收起，on=放下（展开）
        }

    def snapshot(self):
        return copy.deepcopy(self._state)

    def get(self, device):
        return copy.deepcopy(self._state.get(device))

    def execute(self, device, action, params=None):
        """执行一个动作，返回 (success, result_dict)。

        action: on / off / set。set 时 params 带目标值，
        如 ac: {"mode": "cool"|"heat", "temperature": 24}，
        light: {"brightness": 100}。
        """
        params = params or {}
        if device not in self._state:
            return False, {"device": device, "action": action, "success": False,
                           "error": f"未知执行器: {device}"}
        if action not in ("on", "off", "set"):
            return False, {"device": device, "action": action, "success": False,
                           "error": f"未知动作: {action}"}
        st = self._state[device]
        if action == "on":
            st["state"] = "on"
            if device == "ac" and "temperature" in params:
                st["temperature"] = params["temperature"]
            if device == "ac" and "mode" in params:
                st["mode"] = params["mode"]
            if device == "light" and "brightness" in params:
                st["brightness"] = params["brightness"]
        elif action == "off":
            st["state"] = "off"
        elif action == "set":
            # set：调整目标值并投入运行。平台侧 R3/R4 用 set 下发空调
            # 目标温度（{"mode":"cool","temperature":24}），语义是“制冷到 24℃”，
            # 只改目标值不拉起空调会被理解为“没执行”，故 set 同时开机。
            st["state"] = "on"
            if "temperature" in params:
                st["temperature"] = params["temperature"]
            if "mode" in params:
                st["mode"] = params["mode"]
            if "brightness" in params:
                st["brightness"] = params["brightness"]
            if "state" in params:
                st["state"] = params["state"]
        result = {"device": device, "action": action, "success": True,
                  "state": copy.deepcopy(st)}
        return True, result
