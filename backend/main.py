import os
import hmac

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pathlib import Path
from fastapi.responses import FileResponse

app = FastAPI(title="ScreenPilot Backend")

ACCESS_TOKEN = os.environ.get("SCREENPILOT_TOKEN", "")


def token_ok(ws: WebSocket) -> bool:
    given = ws.query_params.get("token", "")
    return bool(ACCESS_TOKEN) and hmac.compare_digest(given.encode(), ACCESS_TOKEN.encode())

# One "room" per laptop. Each room holds the laptop connection
# and the phone connections that are watching it.
# Example: rooms["dev1"] = {"laptop": <ws or None>, "phones": {<ws>, ...}}
rooms = {}


def get_room(device_id: str) -> dict:
    if device_id not in rooms:
        rooms[device_id] = {"laptop": None, "phones": set()}
    return rooms[device_id]


async def send_to_phones(room: dict, message: dict):
    """Send a message to every phone in the room, dropping dead connections."""
    dead = []
    for phone in room["phones"]:
        try:
            await phone.send_json(message)
        except Exception:
            dead.append(phone)
    for phone in dead:
        room["phones"].discard(phone)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.websocket("/ws/laptop/{device_id}")
async def laptop_socket(ws: WebSocket, device_id: str):
    if not token_ok(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    room = get_room(device_id)
    room["laptop"] = ws
    await send_to_phones(room, {"type": "device.status", "device_id": device_id, "online": True})
    try:
        while True:
            message = await ws.receive_json()
            await send_to_phones(room, message)  # laptop -> phones
    except WebSocketDisconnect:
        pass
    finally:
        if room["laptop"] is ws:
            room["laptop"] = None
        await send_to_phones(room, {"type": "device.status", "device_id": device_id, "online": False})


@app.websocket("/ws/phone/{device_id}")
async def phone_socket(ws: WebSocket, device_id: str):
    if not token_ok(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    room = get_room(device_id)
    room["phones"].add(ws)
    # Tell the phone straight away whether the laptop is online
    await ws.send_json({
        "type": "device.status",
        "device_id": device_id,
        "online": room["laptop"] is not None,
    })
    try:
        while True:
            message = await ws.receive_json()
            laptop = room["laptop"]
            if laptop is None:
                await ws.send_json({"type": "error", "message": "Laptop is offline"})
            else:
                await laptop.send_json(message)  # phone -> laptop
    except WebSocketDisconnect:
        pass
    finally:
        room["phones"].discard(ws)