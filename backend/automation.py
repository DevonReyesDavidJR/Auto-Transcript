"""Start discovery and production independently so a blocked feed never stalls queued work."""
from datetime import date
from pathlib import Path
import re
import shutil
import time

from backend.series import LOCAL, SeriesStore


def today():
    return date.today().isoformat()


class Studio:
    def __init__(self, db, paths, pipeline):
        self.store = SeriesStore(db)
        self.paths = paths
        self.db = db
        self.pipeline = pipeline
        self.store.adopt_local()

    def source(self, interactive=False):
        from backend.providers.douyin.discovery import Discovery

        return Discovery(self.db.get_settings(), self.paths.data_dir / "dtk", interactive=interactive)

    def status(self):
        state = self.store.state()
        channel = LOCAL
        day = today()
        with self.store.lock("discovery") as idle:
            scanning = not idle
        return {
            "enabled": state.get("enabled") == "1", "outputs_dir": str(self.paths.outputs_dir),
            "scanning": scanning, "scan_message": state.get("scan_message", ""),
            "message": state.get("message", ""), "exported": self.store.count(channel, day),
            "next": self.store.next_episode(channel, day), "mixes": self.store.catalogue(channel),
        }

    def discover(self, interactive=False, seed="", mix=""):
        with self.store.lock("discovery") as acquired:
            if not acquired:
                return
            self.store.set(scan_message="Đang quét Douyin…")
            try:
                source = self.source(interactive)
                if mix:
                    items = source.episodes(mix)
                    if not items:
                        raise ValueError("Douyin chưa trả danh sách tập.")
                    self.store.sync(mix, items)
                    message = f"Đã đối chiếu {len(items)} tập."
                else:
                    state = self.store.state()
                    if not seed:
                        candidates = [v.douyin_id for v in self.db.list_videos() if v.channel_id]
                        candidates += [e["douyin_id"] for s in self.store.catalogue("")[:10]
                                       for e in self.store.episodes(s["mix_id"])[:1]]
                        if not candidates:
                            raise ValueError("Chọn video nguồn hoặc quét một kênh trước.")
                        index = int(state.get("seed_index", "0"))
                        seed = candidates[index % len(candidates)]
                        self.store.set(seed_index=str(index + 1))
                    results = source.discover(seed)
                    for item in results:
                        self.store.register(item)
                    approved = self.store.catalogue(LOCAL)
                    for current in approved:
                        if current["approved"] and (current["known"] == 0 or current["done"] >= current["known"]):
                            rows = source.episodes(current["mix_id"])
                            if rows:
                                self.store.sync(current["mix_id"], rows)
                            break
                    message = f"Đã tìm thấy hoặc cập nhật {len(results)} bộ từ video {seed}."
                self.store.set(scan_message=(message + " " + getattr(source, "warning", "")).strip())
            except Exception as exc:
                self.store.set(scan_message=str(exc)[:360])
            finally:
                self.store.set(last_scan=str(time.time()))

    def allowed(self, mix):
        return self.store.state().get("enabled") == "1" and self.store.approved(LOCAL, mix)

    def process(self, entry):
        video_key = entry["douyin_id"]
        if not re.fullmatch(r"[0-9]+", video_key):
            raise ValueError("Mã video Douyin không hợp lệ.")
        output = self.paths.outputs_dir / f"{video_key}_thai.mp4"
        checkpoint = "rendered_" + video_key
        if self.store.state().get(checkpoint) and output.is_file() and output.stat().st_size:
            return output
        if shutil.disk_usage(self.paths.data_dir).free < 4 * 1024**3:
            raise ValueError("Cần ít nhất 4 GiB trống để tiếp tục xử lý.")
        raw = self.paths.raw_dir / f"{video_key}.mp4"
        self.store.set(message=f"Đang lấy nguồn tập {entry['number']}…")
        video = next((v for v in self.db.list_videos() if v.douyin_id == video_key), None)
        if not video or not raw.is_file() or not self.store.state().get("source_" + video_key):
            temp = raw.with_suffix(".partial.mp4")
            meta = self.source().download(video_key, temp)
            if meta.douyin_id != video_key or not temp.stat().st_size:
                raise ValueError("Nguồn tải về chưa khớp tập.")
            temp.replace(raw)
            vid = self.db.upsert_video(meta)
            self.db.restore_video(video_key)  # An approved series still needs an episode deleted from the library.
            self.db.update_video_status(vid, "new", raw_path=str(raw))
            self.store.set(**{"source_" + video_key: "1"})
            video = self.db.get_video(vid)
        if not self.db.get_segments(video.id):
            self.store.set(message=f"Đang nhận dạng và dịch tập {entry['number']}…")
            job = self.db.create_job(video.id, "prepare")
            self.pipeline.prepare_video(video.id, job, automatic=True)
            result = self.db.get_job(job)
            if result.status != "completed":
                raise ValueError(result.error or result.step)
        if not self.db.get_segments(video.id):
            raise ValueError("Tập chưa có lời thoại để dịch.")
        self.store.set(message=f"Đang ghép phụ đề và xuất tập {entry['number']}…")
        job = self.db.create_job(video.id, "render")
        self.pipeline.render_video(video.id, job, automatic=True)
        result = self.db.get_job(job)
        if result.status != "completed" or not output.is_file():
            raise ValueError(result.error or result.step)
        self.store.set(**{checkpoint: str(video.id)})
        return output

    def tick(self):
        with self.store.lock("worker") as owner:
            if not owner or self.store.state().get("enabled") != "1":
                return
            day = today()
            entry = self.store.next_episode(LOCAL, day)
            if not entry:
                self.store.set(message="Đã hết lượt hôm nay hoặc đang chờ bộ đã duyệt.")
                return
            try:
                mix = entry["mix_id"]
                if entry["issue"]:
                    raise ValueError(entry["issue"])
                if not entry["douyin_id"]:
                    self.discover(mix=mix)
                    entry = self.store.next_episode(LOCAL, day)
                    if not entry or not entry["douyin_id"]:
                        raise ValueError("Thiếu tập tiếp theo. Hãy đồng bộ lại danh sách tập.")
                if not self.allowed(mix) or entry["mix_id"] != mix:
                    return
                output = self.process(entry)
                self.store.complete(LOCAL, entry, day, output.name)
                self.store.set(message=f"Đã xuất tập {entry['number']}: {output.name}", retry_at="0")
            except Exception as exc:
                self.store.set(message=str(exc)[:360], retry_at=str(time.time() + 900))
