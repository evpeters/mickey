"""Mickey — a live Walt Disney World companion.

Run:  uvicorn app:app --host 0.0.0.0 --port 3000
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import answers
import auth
import data as parkdata

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"

auth.load_env(BASE_DIR / ".env")


async def warm_cache() -> None:
    try:
        await parkdata.world_live()
        await asyncio.gather(
            *(parkdata.park_schedule(key) for key in parkdata.MAIN_PARKS),
            return_exceptions=True,
        )
        await parkdata.all_ride_names()
    except Exception:
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(warm_cache())
    yield
    task.cancel()


app = FastAPI(title="Mickey", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def passcode_gate(request: Request, call_next):
    """Every page and every data call needs the pass cookie."""
    path = request.url.path
    if auth.needs_gate(path) and not auth.token_ok(request.cookies.get(auth.COOKIE)):
        if path.startswith("/api/"):
            return JSONResponse({"error": "locked"}, status_code=401)
        return RedirectResponse("/lock", status_code=303)
    return await call_next(request)


class ChatIn(BaseModel):
    message: str = Field(default="", max_length=1000)
    context: dict = Field(default_factory=dict)
    refresh: bool = False


class UnlockIn(BaseModel):
    code: str = Field(default="", max_length=200)


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/lock")
async def lock_page(request: Request):
    if not auth.enabled() or auth.token_ok(request.cookies.get(auth.COOKIE)):
        return RedirectResponse("/", status_code=303)
    return FileResponse(
        STATIC_DIR / "lock.html",
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/unlock")
async def unlock(body: UnlockIn, request: Request):
    if not auth.enabled():
        return {"ok": True, "locked": False}
    if not auth.code_ok(body.code):
        return JSONResponse({"ok": False, "error": "wrong code"}, status_code=401)

    secure = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"
    )
    response = JSONResponse({"ok": True})
    response.set_cookie(
        auth.COOKIE,
        auth.make_token(),
        max_age=auth.days() * 86400,
        path="/",
        httponly=True,
        secure=secure,
        samesite="lax",
    )
    return response


@app.get("/manifest.webmanifest")
async def manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
    )


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    # Served from the root so its scope covers the whole app.
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/api/bootstrap")
async def bootstrap(refresh: bool = False) -> dict:
    # One view per park: rides, restaurants, hours, state and true wait age.
    parkdata.start_refresh(refresh)
    views = await asyncio.gather(
        *(parkdata.park_view(key, refresh=refresh) for key in parkdata.MAIN_PARKS),
        return_exceptions=True,
    )

    parks = []
    world: dict[str, dict] = {}
    for key, view in zip(parkdata.MAIN_PARKS, views):
        if not isinstance(view, dict):
            continue
        world[key] = view
        state = view["state"]
        stats = view.get("stats", {})
        info = view.get("info") or {}
        down = sum(
            1 for ride in view.get("rides", [])
            if (ride.get("status") or "").upper() == "DOWN"
        )
        parks.append({
            "key": key,
            "name": parkdata.PARKS[key]["name"],
            "short": {
                "mk": "Magic Kingdom",
                "epcot": "EPCOT",
                "hs": "Hollywood",
                "ak": "Animal Kingdom",
            }.get(key, parkdata.PARKS[key]["name"]),
            "tone": parkdata.PARKS[key]["tone"],
            "average": stats.get("top_average"),
            "open_count": stats.get("open_count", 0),
            "down": down,
            "state": state.get("state"),
            "state_label": state.get("label"),
            "hours": state.get("detail"),
            "closes": parkdata.clock(info.get("closes")) if info and not info.get("closed") else None,
        })

    return {
        "parks": parks,
        "ticker": parkdata.ticker_rows(world),
        "data": parkdata.world_status(world),
        "attribution": "Live data from ThemeParks.wiki",
        "note": "Mickey is an independent helper. Not affiliated with Disney.",
    }


@app.get("/api/rides")
async def rides(ids: str = "", refresh: bool = False) -> dict:
    """Live waits for a few saved rides, in the order asked."""
    wanted = [item for item in ids.split(",") if item][:8]
    if not wanted:
        return {"rides": [], "data": parkdata.world_status({})}

    try:
        parkdata.start_refresh(refresh)
        world = await parkdata.world_live(refresh=refresh)
    except parkdata.DataError:
        world = {}

    found: dict[str, dict] = {}
    for park in world.values():
        for ride in park["rides"]:
            if ride["id"] in wanted:
                found[ride["id"]] = {
                    "id": ride["id"],
                    "name": ride["name"],
                    "wait": ride["wait"],
                    "status": ride["status"],
                    "park": park["name"],
                }

    if len(found) < len(wanted):
        for item in await parkdata.all_ride_names():
            if item["id"] in wanted and item["id"] not in found:
                found[item["id"]] = {
                    "id": item["id"],
                    "name": item["name"],
                    "wait": None,
                    "status": "UNKNOWN",
                    "park": parkdata.PARKS[item["park"]]["name"],
                }

    return {
        "rides": [found[item] for item in wanted if item in found],
        "data": parkdata.world_status(world),
    }


@app.get("/api/names")
async def names() -> dict:
    """Attraction names for the typing suggestions in the composer."""
    try:
        items = await parkdata.all_ride_names()
    except parkdata.DataError:
        items = []
    rides = [
        {"name": item["name"], "park": item.get("park")}
        for item in items
        if item.get("type") == "ATTRACTION" and item.get("name")
    ]
    rides.sort(key=lambda item: item["name"].lower())
    return {"rides": rides}


@app.post("/api/chat")
async def chat(body: ChatIn) -> dict:
    try:
        parkdata.start_refresh(body.refresh)
        reply = await answers.respond(body.message, body.context)
    except parkdata.DataError:
        reply = answers.unknown(
            "The live park data did not load. Wait a minute and ask again.",
            body.context,
        )
    except Exception:
        reply = answers.unknown(
            "Something went wrong on my side. Ask me again in a moment.",
            body.context,
        )
    return reply


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True}
