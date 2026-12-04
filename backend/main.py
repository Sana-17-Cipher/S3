import asyncio
import os
import hmac

import httpx

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pathlib import Path
from fastapi.responses import FileResponse

app = FastAPI(title="ScreenPilot Backend")

ACCESS_TOKEN = os.environ.get("SCREENPILOT_TOKEN", "")


def token_ok(ws: WebSocket) -> bool:
    given = ws.query_params.get("token", "")
    return bool(ACCESS_TOKEN) and hmac.compare_digest(given.encode(), ACCESS_TOKEN.encode())

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")
ALLOWED_EMAILS = {
    e.strip().lower()
    for e in os.environ.get("ALLOWED_EMAILS", "").split(",")
    if e.strip()
}


async def jwt_allowed(jwt: str) -> bool:
    """Ask Supabase who this login belongs to; allow only listed, verified emails."""
    if not (SUPABASE_URL and SUPABASE_KEY and jwt):
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{SUPABASE_URL}/auth/v1/user",
                headers={"apikey": SUPABASE_KEY, "Authorization": f"Bearer {jwt}"},
            )
    except httpx.HTTPError:
        return False
    if r.status_code != 200:
        return False
    user = r.json()
    email = (user.get("email") or "").lower()
    return bool(user.get("email_confirmed_at")) and email in ALLOWED_EMAILS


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
    await ws.accept()
    # The first message must be the Google login: {"type": "auth", "jwt": "..."}
    try:
        first = await asyncio.wait_for(ws.receive_json(), timeout=10)
    except Exception:
        await ws.close(code=1008)
        return
    if first.get("type") != "auth" or not await jwt_allowed(first.get("jwt", "")):
        await ws.close(code=1008)
        return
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