"""amqtt MQTT Broker（原型用，匿名，127.0.0.1:18883）。"""
import asyncio
from amqtt.broker import Broker

CONFIG = {
    "listeners": {"default": {"type": "tcp", "bind": "127.0.0.1:18883"}},
    "sys_interval": 10,
    "auth": {"allow-anonymous": True},
}

async def main():
    broker = Broker(CONFIG)
    await broker.start()
    print("MQTT broker running on 127.0.0.1:18883 (amqtt, anonymous)", flush=True)
    await asyncio.Future()  # run forever

if __name__ == "__main__":
    asyncio.run(main())
