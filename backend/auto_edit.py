"""Prepare and export new library videos on their own, one lane each so the next video is
transcribed while the last one renders."""
import asyncio
import logging

from backend.models import Video

logger = logging.getLogger(__name__)
_MAX_FAILURES = 3  # in a row: likely a dead cookie or a full disk, so stop before every video turns red


def next_new(db, studio) -> Video | None:
    """Most liked new Thai video that is not a series episode (the series worker handles those).
    English films (Phim lẻ) are reviewed and exported by hand."""
    state = studio.store.state()
    return next((v for v in db.list_videos(status="new")
                 if v.subtitle_lang == "th" and not state.get("source_" + v.douyin_id)), None)


async def auto_edit_worker(db, orchestrator, studio, idle_sec: float = 30) -> None:
    ready: asyncio.Queue[int] = asyncio.Queue()

    async def prepare_lane() -> None:
        failures = 0
        while True:
            try:
                video = next_new(db, studio) if db.get_settings().auto_edit else None
                if video is None:
                    await asyncio.sleep(idle_sec)
                    continue
                job = db.create_job(video.id, "prepare")
                await asyncio.to_thread(orchestrator.prepare_video, video.id, job)
                if db.get_job(job).status == "completed":
                    failures = 0
                    await ready.put(video.id)
                    continue
                failures += 1
                if failures >= _MAX_FAILURES:
                    logger.warning("Auto edit switched off after %s failures: %s", failures, db.get_job(job).error)
                    db.save_settings(db.get_settings().model_copy(update={"auto_edit": False}))
                    failures = 0
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Auto prepare failed")
                await asyncio.sleep(idle_sec)

    async def export_lane() -> None:
        while True:
            video_id = await ready.get()
            try:
                video = db.get_video(video_id)
                # Skip if switched off meanwhile, or the user already took it over in the editor.
                if video is None or video.status != "review_ready" or not db.get_settings().auto_edit:
                    continue
                job = db.create_job(video_id, "render")
                await asyncio.to_thread(orchestrator.render_video, video_id, job)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Auto export failed")

    await asyncio.gather(prepare_lane(), export_lane())
