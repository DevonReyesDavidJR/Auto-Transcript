from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

from backend.film_service import FilmFilter, FilmStatus


class FilmRun(BaseModel):
    interactive: bool = False


class FilmAdd(BaseModel):
    ids: list[str] = Field(min_length=1)


def film_routes(service):
    """Phim lẻ: search single AI films, send the chosen ones to Kho video in English."""
    router = APIRouter(prefix="/api/films")

    @router.get("", response_model=FilmStatus)
    def status(show_added: bool = False):
        return service.status(show_added=show_added)

    @router.put("", response_model=FilmStatus)
    def save(payload: FilmFilter):
        service.save(payload)
        return service.status()

    @router.post("/run")
    def run(payload: FilmRun, background: BackgroundTasks):
        if service.status().scanning:
            raise HTTPException(409, "Đang tìm, vui lòng chờ.")
        if not [k for k in service.filter().keywords if k.strip()]:
            raise HTTPException(400, "Thêm ít nhất một từ khoá.")
        background.add_task(service.run, payload.interactive)
        return {"started": True}

    @router.post("/add")
    def add(payload: FilmAdd):
        return service.add(payload.ids)

    return router
