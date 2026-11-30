"""The web server: the settings page (/), the scoreboard (/scoreboard) and their API."""
from __future__ import annotations

import asyncio
import json
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import battlebase, stratagems, wifi
from .scoreboard import Scoreboard
from .settings import Settings

HERE = Path(__file__).parent
DATA = Path(os.environ.get("SCOREHAMMER_DATA", HERE.parent / "data"))
PORT = int(os.environ.get("SCOREHAMMER_PORT", "8080"))

settings = Settings(DATA / "settings.json")
library = stratagems.Library(DATA / "stratagems.json")
board = Scoreboard(settings, library)
net = wifi.Manager() if wifi.enabled() else None



@asynccontextmanager
async def lifespan(_app):
    boot = asyncio.create_task(net.on_boot()) if net else None     # no network: start the hotspot
    yield
    if boot:
        boot.cancel()


app = FastAPI(title="Scorehammer", docs_url=None, redoc_url=None, lifespan=lifespan)
NO_STORE = {"Cache-Control": "no-store"}


@app.middleware("http")
async def captive_portal(request: Request, call_next):
    """On the hotspot every web address leads here (the hotspot's DNS answers with this Pi),
    so send phones checking for a sign-in page (and anything else) to the settings page."""
    if net and net.hotspot_on:
        host = (request.headers.get("host") or "").split(":")[0].lower()
        if host and host not in (wifi.AP_ADDRESS, "localhost", "127.0.0.1", f"{socket.gethostname().lower()}.local"):
            return RedirectResponse(f"http://{wifi.AP_ADDRESS}{'' if PORT == 80 else f':{PORT}'}/", 302)
    return await call_next(request)


def addresses() -> list[str]:
    """This machine's network addresses, so the screen can say where the settings page is."""
    found = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))          # picks the outgoing interface; sends nothing
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        host = socket.gethostname()
        found.append(f"{host}.local")
    except OSError:
        pass
    return found


@app.get("/")
async def settings_page():
    return FileResponse(HERE / "static" / "settings.html", headers=NO_STORE)


@app.get("/scoreboard")
async def scoreboard_page():
    return FileResponse(HERE / "static" / "scoreboard.html", headers=NO_STORE)


# ── the picture shown when there's no game ────────────────────────────────────

IDLE_TYPES = {b"GIF87a": "image/gif", b"GIF89a": "image/gif", b"\x89PNG": "image/png",
              b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp"}
IDLE_MAX_BYTES = 25 * 1024 * 1024


def idle_path() -> Path:
    return DATA / "idle-image"


def idle_type(head: bytes) -> str | None:
    """The image type from the file's first bytes (not from what the browser claims)."""
    for magic, kind in IDLE_TYPES.items():
        if head.startswith(magic) and (kind != "image/webp" or head[8:12] == b"WEBP"):
            return kind
    return None


def idle_image_url() -> str | None:
    p = idle_path()
    return f"/idle-image?v={int(p.stat().st_mtime)}" if p.exists() else None


@app.get("/idle-image")
async def idle_image():
    p = idle_path()
    if not p.exists():
        raise HTTPException(404, "No picture set")
    with open(p, "rb") as f:
        kind = idle_type(f.read(16)) or "application/octet-stream"
    return FileResponse(p, media_type=kind, headers={"Cache-Control": "max-age=31536000"})   # ?v= changes with it


@app.put("/api/idle-image")
async def set_idle_image(request: Request):
    """The picture (an animated GIF, or PNG / JPEG / WebP) shown when no game is set.
    The body is the file itself."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > IDLE_MAX_BYTES:
            raise HTTPException(413, f"The picture is over {IDLE_MAX_BYTES // 1024 // 1024} MB")
    if not idle_type(bytes(data[:16])):
        raise HTTPException(422, "That isn't a GIF, PNG, JPEG or WebP picture")
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = idle_path().with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(idle_path())
    return {"idleImage": idle_image_url(),
           "idleBackground": settings["idle_background"]}


@app.delete("/api/idle-image")
async def remove_idle_image():
    idle_path().unlink(missing_ok=True)
    return {"idleImage": None}


@app.get("/api/info")
async def info():
    out = {"addresses": addresses(), "port": PORT, "hotspot": None, "idleImage": idle_image_url(),
           "idleBackground": settings["idle_background"]}
    if net and net.hotspot_on:
        out["hotspot"] = {"name": wifi.AP_SSID, "address": wifi.AP_ADDRESS}
    return out


@app.get("/api/scoreboard")
async def scoreboard_state(battle: str = ""):
    """Round, phase, CP, VP and the stratagems each player can use now. battle= shows
    another game (a BattleBase link or id) than the one set on the settings page."""
    try:
        return await board.state(battle)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except (ValueError, httpx.HTTPError) as e:
        raise HTTPException(502, f"BattleBase: {e}")


# ── settings ────────────────────────────────────────────────────────────────────

class SettingsBody(BaseModel):
    """Leave a field out (or null) to keep it; an empty token clears it."""
    follow: Literal["game", "player"] | None = None
    battle_url: str | None = Field(None, max_length=500)
    player: str | None = Field(None, max_length=100)
    battlebase_token: str | None = Field(None, max_length=4000)
    show_when: bool | None = None
    idle_background: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")


@app.get("/api/settings")
async def get_settings():
    return settings.public()


@app.put("/api/settings")
async def put_settings(body: SettingsBody):
    changes = {k: (v.strip() if isinstance(v, str) else v) for k, v in body.model_dump().items() if v is not None}
    if changes.get("battle_url") and not battlebase.parse_battle_id(changes["battle_url"]):
        raise HTTPException(422, "That isn't a BattleBase game link")
    settings.update(**changes)
    return settings.public()


@app.get("/api/games")
async def games(player: str):
    """A BattleBase player's recent games, to pick one from."""
    try:
        return (await battlebase.player_games(player, settings["battlebase_token"]))[:15]
    except LookupError as e:
        raise HTTPException(404, str(e))
    except (ValueError, httpx.HTTPError) as e:
        raise HTTPException(502, f"BattleBase: {e}")


# ── stratagems ──────────────────────────────────────────────────────────────────

@app.get("/api/stratagems")
async def stratagem_summary():
    return library.summary()


@app.post("/api/stratagems/wahapedia")
async def stratagems_from_wahapedia():
    """Download the current stratagems from Wahapedia's data export."""
    try:
        data = await stratagems.from_wahapedia()
    except (ValueError, httpx.HTTPError) as e:
        raise HTTPException(502, f"Wahapedia: {e}")
    return library.replace(data)


@app.post("/api/stratagems/file")
async def stratagems_from_file(data: dict = Body(...)):
    try:
        return library.replace(data | {"source": data.get("source") or "file"})
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/stratagems/file")
async def stratagems_file():
    """The library as a file, to load onto another scoreboard."""
    if not library.loaded:
        raise HTTPException(404, "No stratagems loaded")
    return Response(json.dumps(library.data), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="stratagems.json"'})


# ── Wi-Fi (on a Pi installed with kiosk/install.sh) ────────────────────────────

class JoinBody(BaseModel):
    ssid: str = Field(..., min_length=1, max_length=32)
    password: str = Field("", max_length=63)


def _need_wifi():
    if not net:
        raise HTTPException(404, "Wi-Fi setup is only on a Scorehammer Pi")


@app.get("/api/wifi")
async def wifi_status():
    if not net:
        return {"available": False}
    try:
        return await net.status()
    except wifi.WifiError as e:
        return {"available": False, "error": str(e)}


@app.post("/api/wifi/scan")
async def wifi_scan():
    _need_wifi()
    try:
        await net.scan()
    except wifi.WifiError as e:
        raise HTTPException(502, str(e))
    return await net.status()


@app.post("/api/wifi/join")
async def wifi_join(body: JoinBody):
    """Join a network. Answers straight away: the join happens just after, and if this page
    is open over the hotspot, the phone is cut off when the hotspot stops."""
    _need_wifi()
    if body.password and len(body.password) < 8:
        raise HTTPException(422, "Wi-Fi passwords are at least 8 characters")
    try:
        net.join_later(body.ssid, body.password)
    except wifi.WifiError as e:
        raise HTTPException(409, str(e))
    return {"joining": body.ssid}
