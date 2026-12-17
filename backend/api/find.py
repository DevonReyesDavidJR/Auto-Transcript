import asyncio
import logging
import re

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

from backend.finder import Finder, FindFilter, FindStatus

logger = logging.getLogger(__name__)


class Topic(BaseModel):
    text: str = Field(max_length=200)


class FindRun(BaseModel):
    interactive: bool = False


async def find_worker(finder: Finder):
    while True:
        await asyncio.sleep(60)
        try:
            if finder.due():
                await asyncio.to_thread(finder.run)
        except Exception:
            logger.exception("Scheduled video search failed")


def find_routes(finder: Finder):
    router = APIRouter(prefix="/api/find")

    @router.get("", response_model=FindStatus)
    def status():
        return finder.status()

    @router.put("", response_model=FindStatus)
    def save(payload: FindFilter):
        finder.save(payload)
        return finder.status()

    @router.post("/run")
    def run(payload: FindRun, background: BackgroundTasks):
        flt = finder.filter()
        if not flt.channels and not flt.douyin:
            raise HTTPException(400, "Chọn ít nhất một nguồn.")
        if flt.douyin and not flt.terms():
            raise HTTPException(400, "Nhập chủ đề để tìm trên toàn Douyin, hoặc bỏ chọn nguồn này.")
        if finder.status().scanning:
            raise HTTPException(409, "Đang quét, vui lòng chờ.")
        background.add_task(finder.run, payload.interactive)
        return {"started": True}

    @router.post("/translate")
    def translate(payload: Topic):
        """Topic in any language to Chinese keywords. Text already in Chinese is kept as typed."""
        from backend.providers.ai.translate import _translate_via_gtx

        words = [w.strip() for w in re.split(r"[,，、;；\n]+", payload.text) if w.strip()]
        try:
            return {"keywords": ", ".join(
                w if re.search(r"[一-鿿]", w) else _translate_via_gtx(w, source="auto", target="zh-CN")
                for w in words[:5]
            )}
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(502, "Chưa dịch được chủ đề. Hãy gõ thẳng từ khoá tiếng Trung.") from exc

    return router
