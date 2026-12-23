"""Start discovery and production independently so a blocked feed never stalls queued work."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import logging
from pathlib import Path
import re
import shutil
import time

from backend.files import place
from backend.models import Segment
from backend.music import first_link, safe_filename, unique_path
from backend.series import LOCAL, LOCAL_EN, SeriesStore

# The English line's own switch, messages and schedule. Per-video checkpoints (source_<id>,
# rendered_<id>) stay shared: a Douyin id is in one line only, and Kho video's auto-edit reads them.
_OWN = {"enabled", "message", "scan_message", "retry_at", "last_scan", "seed_index", "per_day"}
_TAKEN_THAI = "Đã có trong Kho video (tiếng Thái)."
logger = logging.getLogger(__name__)


def today():
    return date.today().isoformat()


class Studio:
    """The series line of one subtitle language: Series (Thai) or Phim bộ (English)."""

    def __init__(self, db, paths, pipeline, lang="th", translate_title=None):
        self.store = SeriesStore(db)
        self.paths = paths
        self.db = db
        self.pipeline = pipeline
        self.lang = lang
        self.channel = LOCAL if lang == "th" else LOCAL_EN
        self.translate_title = translate_title or self._english_title
        self.store.adopt_local()
        # The next episode is downloaded, recognised and translated while this one is exported.
        self._ahead_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="series-ahead")
        self._ahead = None  # (douyin_id, future) of the episode being prepared ahead

    def _key(self, name):
        return ("en_" + name) if self.lang == "en" and name in _OWN else name

    def get(self, name, default=""):
        return self.store.state().get(self._key(name), default)

    def put(self, **values):
        self.store.set(**{self._key(k): v for k, v in values.items()})

    def per_day(self):
        try:
            return max(1, int(self.get("per_day", "10")))
        except ValueError:
            return 10

    def _english_title(self, title):
        """The collection's English name, once; the Chinese one if it cannot be translated."""
        translator = self.pipeline._translator(self.db.get_settings(), "en")
        line = translator.translate_segments([Segment(index=0, start_sec=0, end_sec=0, zh_text=title)])[0]
        return " ".join(line.th_text.split())

    def source(self, interactive=False):
        from backend.providers.douyin.discovery import Discovery

        return Discovery(self.db.get_settings(), self.paths.data_dir / "dtk", interactive=interactive)

    def status(self):
        day = today()
        with self.store.lock(self._lock("discovery")) as idle:
            scanning = not idle
        return {
            "enabled": self.get("enabled") == "1", "outputs_dir": str(self.paths.outputs_dir),
            "scanning": scanning, "scan_message": self.get("scan_message"),
            "message": self.get("message"), "exported": self.store.count(self.channel, day),
            "next": self.store.next_episode(self.channel, day, self.per_day(), self.lang),
            "mixes": self.store.catalogue(self.channel, self.lang), "per_day": self.per_day(),
        }

    def _lock(self, name):
        return name if self.lang == "th" else name + "-en"

    def _register(self, item, refused):
        try:
            self.store.register(item, self.lang)
        except ValueError as exc:
            refused.append(f"{item.get('title') or item['mix_id']}: {exc}")
            return
        if self.lang == "en":
            current = next((m for m in self.store.catalogue(self.channel, self.lang)
                            if m["mix_id"] == item["mix_id"]), None)
            if current is not None and not current["display_title"]:
                try:
                    title = self.translate_title(item["title"])
                except Exception:
                    title = ""
                self.store.rename(item["mix_id"], title or item["title"])

    def resolve(self, link):
        """The video id behind a pasted episode link; a short v.douyin.com link is asked of Douyin."""
        from backend.providers.douyin import get_douyin_provider

        return get_douyin_provider(self.db.get_settings()).fetch_single_video(link).douyin_id

    def _seed_from(self, text):
        link = first_link(text)
        found = re.search(r"(?:/video/|[?&]modal_id=)(\d+)", link)  # jingxuan?modal_id= is Douyin's video player too
        return found.group(1) if found else self.resolve(link)

    def discover(self, interactive=False, seed="", mix="", link=""):
        with self.store.lock(self._lock("discovery")) as acquired:
            if not acquired:
                return
            self.put(scan_message="Đang quét Douyin…")
            refused = []
            try:
                source = self.source(interactive)
                if mix:
                    items = source.episodes(mix)
                    if not items:
                        raise ValueError("Douyin chưa trả danh sách tập.")
                    self.store.sync(mix, items)
                    message = f"Đã đối chiếu {len(items)} tập."
                else:
                    if link and not seed:
                        seed = self._seed_from(link)
                    if not seed and self.lang == "en":
                        raise ValueError("Dán link một tập phim để tìm bộ.")
                    if not seed:
                        candidates = [v.douyin_id for v in self.db.list_videos() if v.channel_id]
                        candidates += [e["douyin_id"] for s in self.store.catalogue("", self.lang)[:10]
                                       for e in self.store.episodes(s["mix_id"])[:1]]
                        if not candidates:
                            raise ValueError("Chọn video nguồn hoặc quét một kênh trước.")
                        index = int(self.get("seed_index", "0"))
                        seed = candidates[index % len(candidates)]
                        self.put(seed_index=str(index + 1))
                    results = source.discover(seed, film=True) if self.lang == "en" else source.discover(seed)
                    for item in results:
                        self._register(item, refused)
                    approved = self.store.catalogue(self.channel, self.lang)
                    for current in approved:
                        if current["approved"] and (current["known"] == 0 or current["done"] >= current["known"]):
                            rows = source.episodes(current["mix_id"])
                            if rows:
                                self.store.sync(current["mix_id"], rows)
                            break
                    message = f"Đã tìm thấy hoặc cập nhật {len(results) - len(refused)} bộ từ video {seed}."
                    if refused:
                        message += " Bỏ qua: " + "; ".join(refused)
                self.put(scan_message=(message + " " + getattr(source, "warning", "")).strip()[:360])
            except Exception as exc:
                self.put(scan_message=str(exc)[:360])
            finally:
                self.put(last_scan=str(time.time()))

    def allowed(self, mix):
        return self.get("enabled") == "1" and self.store.approved(self.channel, mix)

    def _check(self, video_key):
        if not re.fullmatch(r"[0-9]+", video_key):
            raise ValueError("Mã video Douyin không hợp lệ.")
        taken = self.db.video_lang(video_key)
        if taken is not None and taken != self.lang:
            raise ValueError({"th": _TAKEN_THAI, "vi": "Đã có trong Kho video, phụ đề tiếng Việt."}.get(
                taken, "Đã có trong Phim (tiếng Anh)."))

    def _output(self, video_key):
        return self.paths.outputs_dir / f"{video_key}_{'thai' if self.lang == 'th' else 'en'}.mp4"

    def _ready(self, entry, say=True):
        """Download and prepare (recognise, translate, scan) an episode, once; its library video."""
        video_key = entry["douyin_id"]
        note = self.put if say else (lambda **_: None)
        raw = self.paths.raw_dir / f"{video_key}.mp4"
        note(message=f"Đang lấy nguồn tập {entry['number']}…")
        video = next((v for v in self.db.list_videos() if v.douyin_id == video_key), None)
        if not video or not raw.is_file() or not self.store.state().get("source_" + video_key):
            temp = raw.with_suffix(".partial.mp4")
            meta = self.source().download(video_key, temp)
            if meta.douyin_id != video_key or not temp.stat().st_size:
                raise ValueError("Nguồn tải về chưa khớp tập.")
            temp.replace(raw)
            vid = self.db.upsert_video(meta, lang=self.lang)
            self.db.restore_video(video_key)  # An approved series still needs an episode deleted from the library.
            self.db.update_video_status(vid, "new", raw_path=str(raw))
            self.store.set(**{"source_" + video_key: "1"})
            video = self.db.get_video(vid)
        if not self.db.get_segments(video.id):
            note(message=f"Đang nhận dạng và dịch tập {entry['number']}…")
            job = self.db.create_job(video.id, "prepare")
            self.pipeline.prepare_video(video.id, job, automatic=True)
            result = self.db.get_job(job)
            if result.status != "completed":
                raise ValueError(result.error or result.step)
        if not self.db.get_segments(video.id):
            raise ValueError("Tập chưa có lời thoại để dịch.")
        return video

    def _wait_ahead(self, video_key=None):
        """Let the episode prepared ahead finish first: it is this one (video_key), or any (None)."""
        ahead = self._ahead
        if ahead and (video_key is None or ahead[0] == video_key):
            try:
                ahead[1].result()
            except Exception:
                pass  # its own turn reports the problem

    def _prepare_next(self, entry):
        """Start preparing the episode after entry in the background, for the encoder and the CPU to work
        at once. Any failure is left for that episode's own turn to meet and report."""
        if self._ahead and not self._ahead[1].done():
            return
        following = next((e for e in self.store.episodes(entry["mix_id"]) if e["number"] == entry["number"] + 1), None)
        if not following:
            return
        key = following["douyin_id"]
        if self.store.state().get("rendered_" + key):
            return
        try:
            self._check(key)
        except ValueError:
            return
        if shutil.disk_usage(self.paths.data_dir).free < 8 * 1024**3:
            return  # two episodes at once need room for both

        def run():
            try:
                self._ready({**following, "mix_id": entry["mix_id"]}, say=False)
            except Exception:
                logger.info("Preparing episode %s ahead failed", following["number"], exc_info=True)

        self._ahead = (key, self._ahead_pool.submit(run))

    def process(self, entry):
        video_key = entry["douyin_id"]
        self._check(video_key)
        output = self._output(video_key)
        checkpoint = "rendered_" + video_key
        if self.store.state().get(checkpoint) and output.is_file() and output.stat().st_size:
            return output
        if shutil.disk_usage(self.paths.data_dir).free < 4 * 1024**3:
            raise ValueError("Cần ít nhất 4 GiB trống để tiếp tục xử lý.")
        self._wait_ahead(video_key)
        video = self._ready(entry)
        self._prepare_next(entry)
        self.put(message=f"Đang ghép phụ đề và xuất tập {entry['number']}…")
        job = self.db.create_job(video.id, "render")
        self.pipeline.render_video(video.id, job, automatic=True)
        result = self.db.get_job(job)
        if result.status != "completed" or not output.is_file():
            raise ValueError(result.error or result.step)
        self.store.set(**{checkpoint: str(video.id)})
        return output

    def restart(self, mix):
        """Make a series again from episode 1: its exported files go, and every episode is recognised,
        translated, scanned and exported anew. Downloaded sources are kept."""
        with self.store.lock("worker") as owner:
            if not owner:
                raise RuntimeError("Đang xuất một tập. Hãy tạm dừng tự động xuất rồi thử lại.")
            self._wait_ahead()  # an episode prepared ahead would otherwise keep its old subtitles
            removed = 0
            videos = {v.douyin_id: v for v in self.db.list_videos()}
            state = self.store.state()
            suffix = "thai" if self.lang == "th" else "en"
            for episode in self.store.episodes(mix):
                key = episode["douyin_id"]
                for path in (state.get("placed_" + key, ""), self.paths.outputs_dir / f"{key}_{suffix}.mp4"):
                    if path and Path(path).is_file():
                        Path(path).unlink()
                        removed += 1
                self.store.forget("rendered_" + key, "placed_" + key)
                video = videos.get(key)
                if video is not None and video.subtitle_lang == self.lang:
                    self.db.replace_segments(video.id, [])
                    self.db.update_video_status(video.id, "new", captions=[], notes=[])
            self.store.unpublish(self.channel, mix)
            self.put(retry_at="0", message=f"Đã đặt lại bộ, xoá {removed} tập đã xuất. Sẽ làm lại từ tập 1.")
            return removed

    def _to_phim(self, entry, output):
        """Phim bộ: Phim/<series title>/Ep NN - <episode title>.mp4 in the export folder."""
        from backend.config import export_dir

        placed = self.store.state().get("placed_" + entry["douyin_id"], "")
        if placed and Path(placed).is_file():
            return Path(placed)
        video = next(v for v in self.db.list_videos() if v.douyin_id == entry["douyin_id"])
        try:
            episode = self.pipeline.ensure_title(video.id)
        except Exception:
            episode = ""
        series = safe_filename(entry.get("display_title") or entry["title"], limit=60)
        name = f"Ep {entry['number']:02d}" + (f" - {episode}" if episode.strip() else "")
        dest = unique_path(export_dir(self.paths, self.db.get_settings()) / "Phim" / series, safe_filename(name))
        place(output, dest)
        self.store.set(**{"placed_" + entry["douyin_id"]: str(dest)})
        output.unlink(missing_ok=True)
        return dest

    def tick(self):
        # One worker lock for both lines: one episode at a time, Thai or English.
        with self.store.lock("worker") as owner:
            if not owner or self.get("enabled") != "1":
                return
            day = today()
            entry = self.store.next_episode(self.channel, day, self.per_day(), self.lang)
            if not entry:
                self.put(message="Đã hết lượt hôm nay hoặc đang chờ bộ đã duyệt.")
                return
            try:
                mix = entry["mix_id"]
                if entry["issue"]:
                    raise ValueError(entry["issue"])
                if not entry["douyin_id"]:
                    self.discover(mix=mix)
                    entry = self.store.next_episode(self.channel, day, self.per_day(), self.lang)
                    if not entry or not entry["douyin_id"]:
                        raise ValueError("Thiếu tập tiếp theo. Hãy đồng bộ lại danh sách tập.")
                if not self.allowed(mix) or entry["mix_id"] != mix:
                    return
                placed = self.store.state().get("placed_" + entry["douyin_id"], "")
                if self.lang == "en" and placed and Path(placed).is_file():
                    output = Path(placed)
                else:
                    output = self.process(entry)
                    if self.lang == "en":
                        output = self._to_phim(entry, output)
                self.store.complete(self.channel, entry, day, output.name)
                self.put(message=f"Đã xuất tập {entry['number']}: {output.name}", retry_at="0")
            except Exception as exc:
                self.put(message=str(exc)[:360], retry_at=str(time.time() + 900))
