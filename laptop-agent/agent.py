import asyncio
import json
import shutil
import sys
import time
import os
from pathlib import Path
import httpx
import websockets

sys.stdout.reconfigure(encoding="utf-8")

BASE_URL = os.environ.get("SCREENPILOT_URL", "ws://localhost:8000")
TOKEN = os.environ.get("SCREENPILOT_TOKEN", "")  # legacy, removed in Step 5
HTTP_URL = BASE_URL.replace("ws", "http", 1)  # ws -> http, wss -> https
DEVICE_FILE = Path.home() / ".screenpilot" / "device.json"

# SECURITY: agents may only run inside these folders.
# The phone sends a project NAME, never a raw path.
ALLOWED_PROJECTS = {
    "sandbox": r"C:\sandbox\test1",
}

running_tasks = set()


async def run_task(ws, msg):
    task_id = msg["task_id"]
    prompt = msg.get("prompt", "")
    folder = ALLOWED_PROJECTS.get(msg.get("project"))

    async def send(payload):
        await ws.send(json.dumps(payload))

    if folder is None:
        await send({"type": "task.finished", "task_id": task_id,
                    "status": "failed", "error": "Project not allowed"})
        return

    exe = shutil.which("opencode")
    if exe is None:
        await send({"type": "task.finished", "task_id": task_id,
                    "status": "failed", "error": "opencode not found"})
        return

    await send({"type": "task.status", "task_id": task_id, "status": "running"})

    proc = await asyncio.create_subprocess_exec(
        exe, "run", "--format", "json", prompt,
        cwd=folder,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        limit=10 * 1024 * 1024,  # allow long JSON lines
    )

    start = time.time()
    session_id = None
    tokens = 0
    cost = 0.0

    async for raw in proc.stdout:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue

        session_id = event.get("sessionID", session_id)
        kind = event.get("type")
        part = event.get("part", {})

        if kind == "tool_use":
            state = part.get("state", {})
            await send({"type": "task.event", "task_id": task_id, "kind": "tool",
                        "text": f"{part.get('tool')} -> {state.get('title')}"})
        elif kind == "text":
            await send({"type": "task.event", "task_id": task_id, "kind": "text",
                        "text": part.get("text", "")})
        elif kind == "step_finish":
            tokens += part.get("tokens", {}).get("total", 0)
            cost += part.get("cost", 0)

    code = await proc.wait()
    await send({
        "type": "task.finished",
        "task_id": task_id,
        "status": "completed" if code == 0 else "failed",
        "session_id": session_id,
        "seconds": round(time.time() - start, 1),
        "tokens": tokens,
        "cost": cost,
    })
def load_device():
    try:
        return json.loads(DEVICE_FILE.read_text())
    except (OSError, ValueError):
        return None


def pair():
    """One-time pairing: trade the 6-digit code from the web page for device_id + secret."""
    code = input("Pairing code: ").strip()
    name = input("Name for this laptop [My laptop]: ").strip() or "My laptop"
    r = httpx.post(f"{HTTP_URL}/api/pair/claim",
                   json={"code": code, "name": name}, timeout=60)  # 60 s: free server may be asleep
    if r.status_code != 200:
        print("Pairing failed:", r.json().get("detail", r.status_code))
        sys.exit(1)
    DEVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
    DEVICE_FILE.write_text(json.dumps(r.json()))
    print("Paired. Now run: python agent.py")
async def main():
    device = load_device()
    if device:
        server_url = f"{BASE_URL}/ws/laptop/{device['device_id']}"
        auth = json.dumps({"type": "auth", "secret": device["secret"]})
    elif TOKEN:
        server_url = f"{BASE_URL}/ws/laptop/dev1?token={TOKEN}"  # legacy
        auth = None
    else:
        print("This laptop is not paired. Run: python agent.py pair")
        return
    while True:  # reconnect forever if the connection drops
        try:
            async with websockets.connect(server_url) as ws:
                if auth:
                    await ws.send(auth)
                print("Connected to backend. Waiting for tasks...")
                async for raw in ws:
                    msg = json.loads(raw)
                    print("Received:", msg)
                    if msg.get("type") == "task.start":
                        t = asyncio.create_task(run_task(ws, msg))
                        running_tasks.add(t)
                        t.add_done_callback(running_tasks.discard)
        except websockets.ConnectionClosed as e:
            code = getattr(getattr(e, "rcvd", None), "code", None)
            if code == 1008:
                print("Server rejected this laptop. Pair again: python agent.py pair")
                return
            print(f"Disconnected ({e}). Retrying in 3 seconds...")
            await asyncio.sleep(3)
        except (OSError, websockets.WebSocketException) as e:
            print(f"Disconnected ({e}). Retrying in 3 seconds...")
            await asyncio.sleep(3)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "pair":
        pair()
    else:
        asyncio.run(main())