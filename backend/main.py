import asyncio
import hashlib
import os
import hmac
import secrets
import time
from uuid import UUID
import httpx
from pathlib import Path
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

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

SUPABASE_SECRET_KEY = os.environ.get("SUPABASE_SECRET_KEY", "")
PAIR_TTL = 600  # seconds a pairing code stays valid (10 minutes)

# Pairing codes live in memory only: code -> {"user_id": ..., "expires": ...}
pairing_codes = {}
claim_failures = []  # timestamps of recent wrong codes


async def get_allowed_user(jwt: str):
    """Like jwt_allowed, but returns the Supabase user dict (or None)."""
    if not (SUPABASE_URL and SUPABASE_KEY and jwt):
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{SUPABASE_URL}/auth/v1/user",
                headers={"apikey": SUPABASE_KEY, "Authorization": f"Bearer {jwt}"},
            )
    except httpx.HTTPError:
        return None
    if r.status_code != 200:
        return None
    user = r.json()
    email = (user.get("email") or "").lower()
    if user.get("email_confirmed_at") and email in ALLOWED_EMAILS:
        return user
    return None


def purge_codes():
    now = time.time()
    for c in [c for c, v in pairing_codes.items() if v["expires"] < now]:
        del pairing_codes[c]


class ClaimBody(BaseModel):
    code: str
    name: str = "My laptop"
async def device_secret_ok(device_id: str, secret: str) -> bool:
    """Laptop login: hash the secret and compare it with the hash in the devices table."""
    if not (SUPABASE_URL and SUPABASE_SECRET_KEY and secret):
        return False
    try:
        device_id = str(UUID(device_id))  # must be a real UUID, blocks odd query text
    except ValueError:
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{SUPABASE_URL}/rest/v1/devices",
                headers={"apikey": SUPABASE_SECRET_KEY},
                params={"id": f"eq.{device_id}", "select": "secret_hash"},
            )
    except httpx.HTTPError:
        return False
    if r.status_code != 200:
        return False
    rows = r.json()
    if not rows or not rows[0].get("secret_hash"):
        return False
    given = hashlib.sha256(secret.encode()).hexdigest()
    return hmac.compare_digest(given, rows[0]["secret_hash"])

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

@app.post("/api/pair/start")
async def pair_start(authorization: str = Header("")):
    """Logged-in user asks for a 6-digit code to pair a laptop."""
    user = await get_allowed_user(authorization.removeprefix("Bearer ").strip())
    if not user:
        raise HTTPException(status_code=401, detail="Not allowed")
    purge_codes()
    # one active code per user
    for c in [c for c, v in pairing_codes.items() if v["user_id"] == user["id"]]:
        del pairing_codes[c]
    while True:
        code = f"{secrets.randbelow(1_000_000):06d}"
        if code not in pairing_codes:
            break
    pairing_codes[code] = {"user_id": user["id"], "expires": time.time() + PAIR_TTL}
    return {"code": code, "expires_in": PAIR_TTL}


@app.post("/api/pair/claim")
async def pair_claim(body: ClaimBody):
    """Laptop trades a valid code for a device_id + secret (secret shown once)."""
    now = time.time()
    claim_failures[:] = [t for t in claim_failures if now - t < 60]
    if len(claim_failures) >= 10:
        raise HTTPException(status_code=429, detail="Too many attempts, wait a minute")
    purge_codes()
    entry = pairing_codes.pop(body.code.strip(), None)  # pop = single use
    if entry is None:
        claim_failures.append(now)
        raise HTTPException(status_code=400, detail="Invalid or expired code")
    if not (SUPABASE_URL and SUPABASE_SECRET_KEY):
        raise HTTPException(status_code=500, detail="Server not configured")

    secret = secrets.token_urlsafe(32)
    secret_hash = hashlib.sha256(secret.encode()).hexdigest()
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                f"{SUPABASE_URL}/rest/v1/devices",
                headers={"apikey": SUPABASE_SECRET_KEY, "Prefer": "return=representation"},
                json={
                    "user_id": entry["user_id"],
                    "name": body.name.strip()[:60] or "My laptop",
                    "secret_hash": secret_hash,
                },
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Database unreachable")
    if r.status_code not in (200, 201):
        raise HTTPException(status_code=502, detail="Could not create device")
    return {"device_id": r.json()[0]["id"], "secret": secret}


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.websocket("/ws/laptop/{device_id}")
async def laptop_socket(ws: WebSocket, device_id: str):
    legacy = token_ok(ws)  # old shared token, removed in Step 5
    await ws.accept()
    if not legacy:
        # New login: first message must be {"type":"auth","secret":"..."}
        try:
            first = await asyncio.wait_for(ws.receive_json(), timeout=10)
        except Exception:
            await ws.close(code=1008)
            return
        if first.get("type") != "auth" or not await device_secret_ok(device_id, first.get("secret", "")):
            await ws.close(code=1008)
            return
        await ws.send_json({"type": "auth.ok"})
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