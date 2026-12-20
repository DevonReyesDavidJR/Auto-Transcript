import asyncio
import logging
import time

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

from backend.automation import Studio

logger = logging.getLogger(__name__)


class Scan(BaseModel):
    seed: str = Field("", pattern=r"^[0-9]{0,25}$")
    link: str = Field("", max_length=2000)  # a pasted episode link, resolved in the background
    interactive: bool = False


class Approval(BaseModel):
    approved: bool


class Run(BaseModel):
    enabled: bool


class PerDay(BaseModel):
    per_day: int = Field(ge=1, le=50)


class Rename(BaseModel):
    title: str = Field(max_length=120)


async def worker(studio: Studio, scan: bool):
    """scan: look for new collections every 6 hours (Thai Series only; Phim bộ starts from a pasted link).
    Otherwise export the next episode when due."""
    while True:
        try:
            if studio.get("enabled") == "1":
                if scan:
                    if time.time() - float(studio.get("last_scan", "0") or 0) >= 21600:
                        await asyncio.to_thread(studio.discover)
                elif time.time() >= float(studio.get("retry_at", "0") or 0):
                    await asyncio.to_thread(studio.tick)
        except Exception:
            logger.exception("Series worker failed")
        await asyncio.sleep(30 if scan else 10)


def routes(studio: Studio, prefix: str = "/api/series"):
    """Series (Thai) at /api/series; the same routes for Phim bộ (English) at /api/films/series."""
    router = APIRouter(prefix=prefix)
    store = studio.store

    def require_mix(mix: str):
        if not any(row["mix_id"] == mix for row in store.catalogue(studio.channel, studio.lang)):
            raise HTTPException(404, "Không tìm thấy bộ.")

    @router.get("")
    def status():
        return studio.status()

    @router.post("/discover")
    def discover(body: Scan, tasks: BackgroundTasks):
        tasks.add_task(studio.discover, body.interactive, body.seed, link=body.link)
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
        store.approve(studio.channel, mix, body.approved)
        studio.put(retry_at="0")
        return studio.status()

    @router.post("/run")
    def run(body: Run):
        studio.put(enabled=str(int(body.enabled)), retry_at="0", last_scan="0",
                   message="Đang khởi động…" if body.enabled else "Đã tạm dừng.")
        return studio.status()

    @router.put("/per-day")
    def per_day(body: PerDay):
        studio.put(per_day=str(body.per_day))
        return studio.status()

    @router.post("/{mix}/restart")
    def restart(mix: str):
        require_mix(mix)
        try:
            studio.restart(mix)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return studio.status()

    @router.patch("/{mix}")
    def rename(mix: str, body: Rename):
        require_mix(mix)
        title = " ".join(body.title.split())
        if not title:
            raise HTTPException(400, "Tên bộ không được để trống.")
        store.rename(mix, title)
        return studio.status()

    return router
