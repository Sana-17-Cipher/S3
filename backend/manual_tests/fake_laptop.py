import asyncio
import json
import websockets


async def main():
    async with websockets.connect("ws://localhost:8000/ws/laptop/dev1") as ws:
        print("Laptop connected, waiting for tasks...")
        async for raw in ws:
            msg = json.loads(raw)
            print("Laptop got:", msg)
            if msg["type"] == "task.start":
                tid = msg["task_id"]
                for out in [
                    {"type": "task.status", "task_id": tid, "status": "running"},
                    {"type": "task.event", "task_id": tid, "kind": "text", "text": "Working on it..."},
                    {"type": "task.finished", "task_id": tid, "status": "completed"},
                ]:
                    await ws.send(json.dumps(out))


asyncio.run(main())