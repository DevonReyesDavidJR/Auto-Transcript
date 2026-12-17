import asyncio
import logging
import time

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

from backend.automation import Studio
from backend.series import LOCAL

logger = logging.getLogger(__name__)


class Scan(BaseModel):
    seed: str = Field("", pattern=r"^[0-9]{0,25}$")
    interactive: bool = False


class Approval(BaseModel):
    approved: bool


class Run(BaseModel):
    enabled: bool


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
        require_mix(mix)
        store.approve(LOCAL, mix, body.approved)
        store.set(retry_at="0")
        return studio.status()

    @router.post("/run")
    def run(body: Run):
        store.set(enabled=str(int(body.enabled)), retry_at="0", last_scan="0",
                  message="Đang khởi động…" if body.enabled else "Đã tạm dừng.")
        return studio.status()

    return router
