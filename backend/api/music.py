from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field

from backend.music_service import MusicFilter, MusicItem, MusicStatus


class MusicRun(BaseModel):
    interactive: bool = False


class MusicDownload(BaseModel):
    ids: list[str] = Field(min_length=1)
    names: dict[str, str] = Field(default_factory=dict)


class MusicLink(BaseModel):
    url: str = Field(min_length=1, max_length=2000)


class MusicRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


def music_routes(service, open_folder):
    """open_folder(path) shows the folder in Explorer/Finder."""
    router = APIRouter(prefix="/api/music")

    @router.get("", response_model=MusicStatus)
    def status(show_downloaded: bool = False):
        return service.status(show_downloaded=show_downloaded)

    @router.put("", response_model=MusicStatus)
    def save(payload: MusicFilter):
        service.save(payload)
        return service.status()

    @router.post("/run")
    def run(payload: MusicRun, background: BackgroundTasks):
        if service.status().scanning:
            raise HTTPException(409, "Đang tìm, vui lòng chờ.")
        if not [k for k in service.filter().keywords if k.strip()]:
            raise HTTPException(400, "Thêm ít nhất một từ khoá.")
        background.add_task(service.run, payload.interactive)
        return {"started": True}

    @router.post("/download")
    def download(payload: MusicDownload, background: BackgroundTasks):
        background.add_task(service.download, payload.ids, payload.names)
        return {"started": True}

    @router.post("/link", response_model=MusicItem)
    def link(payload: MusicLink):
        try:
            return service.add_link(payload.url)
        except Exception as exc:
            raise HTTPException(400, str(exc) or "Không lấy được video từ link này.") from exc

    @router.patch("/{douyin_id}", response_model=MusicItem)
    def rename(douyin_id: str, payload: MusicRename):
        try:
            return service.rename(douyin_id, payload.name)
        except KeyError as exc:
            raise HTTPException(404, "Không thấy video.") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/open-folder")
    def open_folder_route():
        folder = Path(service.status().folder)
        folder.mkdir(parents=True, exist_ok=True)
        open_folder(folder)
        return {"path": str(folder)}

    return router
