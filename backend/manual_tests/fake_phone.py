import asyncio
import json
import websockets


async def main():
    async with websockets.connect("ws://localhost:8000/ws/phone/dev1") as ws:
        await ws.send(json.dumps({
    "type": "task.start",
    "task_id": "t2",
    "project": "windows",
    "prompt": "create a file from_phone.py that prints hello from phone",
}))
        async for raw in ws:
            msg = json.loads(raw)
            print("Phone got:", msg)
            if msg["type"] == "task.finished":
                break


asyncio.run(main())