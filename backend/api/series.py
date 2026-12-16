import asyncio
import logging
import time
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

from backend.automation import Studio

logger = logging.getLogger(__name__)


class Scan(BaseModel):
    seed: str = Field("", pattern=r"^[0-9]{0,25}$")
    interactive: bool = False


class Approval(BaseModel):
    channel: str = ""
    approved: bool


class Login(BaseModel):
    client_json: str = Field("", max_length=16384)


class Run(BaseModel):
    channel: str
    enabled: bool
    privacy: Literal["public", "private"] = "private"


async def worker(studio: Studio, scan: bool):
    while True:
        try:
            state = studio.store.state()
            if state.get("enabled") == "1":
                if scan:
                    if time.time() - float(state.get("last_scan", 0)) >= 21600:
                        await asyncio.to_thread(studio.discover)
                elif time.time() >= float(state.get("retry_at", 0)):
                    await asyncio.to_thread(studio.tick)
        except Exception:
            logger.exception("Series worker failed")
        await asyncio.sleep(30 if scan else 10)


def routes(studio: Studio):
    router = APIRouter(prefix="/api/series")
    store = studio.store

    def require_mix(mix: str):
        if not any(row["mix_id"] == mix for row in store.catalogue("")):
            raise HTTPException(404, "Không tìm thấy bộ.")

    def require_channel(channel: str):
        if not channel or store.state().get("channel") != channel:
            raise HTTPException(409, "Kết nối và xác nhận lại kênh YouTube.")

    @router.get("")
    def status():
        return studio.status()

    @router.post("/discover")
    def discover(body: Scan, tasks: BackgroundTasks):
        tasks.add_task(studio.discover, body.interactive, body.seed)
        return {"queued": True}

    @router.post("/{mix}/sync")
    def sync(mix: str, body: Scan, tasks: BackgroundTasks):
        require_mix(mix)
        tasks.add_task(studio.discover, body.interactive, mix=mix)
        return {"queued": True}

    @router.get("/{mix}/episodes")
    def episodes(mix: str):
        require_mix(mix)
        return store.episodes(mix)

    @router.post("/{mix}/approval")
    def approval(mix: str, body: Approval):
        require_channel(body.channel)
        require_mix(mix)
        store.approve(body.channel, mix, body.approved)
        store.set(retry_at="0")
        return studio.status()

    @router.post("/connect")
    def connect(body: Login):
        with store.lock("account") as available:
            if not available:
                raise HTTPException(409, "Đang kết nối Google.")
            store.set(enabled="0")
            try:
                account = studio.youtube().connect(body.client_json)
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(400, str(exc)) from exc
            store.set(channel=account["id"], channel_title=account["title"], privacy="private",
                      enabled="0", message="Đã kết nối. Hãy kiểm tra kênh trước khi bật lịch đăng.")
            return studio.status()

    @router.post("/disconnect")
    def disconnect(body: Run):
        require_channel(body.channel)
        with store.lock("account") as available:
            if not available:
                raise HTTPException(409, "Đang kết nối Google.")
            store.set(enabled="0", channel="", channel_title="", message="")
            studio.youtube().disconnect()
            return studio.status()

    @router.post("/run")
    def run(body: Run):
        require_channel(body.channel)
        if body.enabled:
            account = studio.youtube().account()
            if not account or account["id"] != body.channel:
                raise HTTPException(409, "Hãy kết nối lại YouTube.")
        store.set(enabled=str(int(body.enabled)), privacy=body.privacy, retry_at="0",
                  last_scan="0", message="Đang khởi động…" if body.enabled else "Đã tạm dừng.")
        return studio.status()

    return router
