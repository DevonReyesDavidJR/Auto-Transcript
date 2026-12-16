"""Series discovery from DTK v5 or a local browser running Douyin's own pages."""
import re
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from backend.models import AppSettings, DouyinVideoMeta
from ._dtk5 import parser
from .base import DouyinFetchError, DouyinVerificationRequired
from .cookie_provider import (
    DOUYIN_USER_AGENT, _find_playwright_chromium, _parse_cookie_header,
    download_direct_stream, normalize_cookie_input,
)
from .dtk import Dtk

FOOD = re.compile(r"美食|家常|厨|烹|做饭|食谱|菜|小吃|面食|面条|火锅|烧烤|炒|炖|蒸|焖|煎|凉拌|下饭|烘焙|甜品|早餐|晚餐|肉|豆腐|饺子|馄饨|米饭|卤味|探店")


def paginate(fetch):
    seen = set()
    cursor = None
    while True:
        page = fetch(cursor)
        yield from page["items"]
        if not page["has_more"]:
            return
        cursor = page.get("cursor")
        if not cursor or cursor in seen:
            raise DouyinFetchError("Danh sách chưa đủ, cursor bị thiếu hoặc lặp")
        seen.add(cursor)


def numbered(mix_id, items):
    """Keep gaps visible to the scheduler. Never infer positions from page order."""
    rows, ids = {}, {}
    for item in items:
        mix = (item.get("raw") or {}).get("mix_info") or {}
        label = str((mix.get("statis") or {}).get("current_episode") or "")
        video = str(item.get("content_id") or "")
        if (str(mix.get("mix_id")) != mix_id or not label.isdecimal()
                or not video.isdecimal() or int(label) < 1):
            raise DouyinFetchError(f"Không xác minh được số tập của video {video}")
        number = int(label)
        if item.get("is_deleted") or item.get("is_private"):
            raise DouyinFetchError(f"Tập {number} đã bị gỡ hoặc đặt riêng tư")
        if (number in rows and rows[number]["douyin_id"] != video) or ids.get(video, number) != number:
            raise DouyinFetchError(f"Trùng số tập hoặc video tại tập {number}")
        ids[video] = number
        rows[number] = dict(number=number, douyin_id=video, title=item["title"])
    if not rows:
        raise DouyinFetchError("Không đọc được danh sách tập")
    return [rows[n] for n in sorted(rows)]


def cards_to_posts(mix_id, cards):
    for path, text in cards:
        video = re.fullmatch(r"/video/(\d+)/?", path)
        label = re.search(r"第\s*(\d+)\s*集", text)
        if video and label:
            mix = dict(mix_id=mix_id, statis=dict(current_episode=label.group(1)))
            yield dict(content_id=video.group(1), title=text[label.end():].strip() or text,
                       raw=dict(mix_info=mix))


class Browser:
    def __init__(self, page, interactive):
        self.page = page
        self.interactive = interactive
        self.batches = {}
        page.on("response", self._observe)

    def _observe(self, response):
        path = urlsplit(response.url).path
        if path not in self.batches or response.status != 200:
            return
        batch = self.batches[path]
        try:
            payload = response.json()
        except Exception:  # Response discarded during a redirect
            return
        if isinstance(payload, dict):
            batch.append(payload)

    def _open(self, path, feed):
        self.batches = {f"/aweme/v1/web/{feed}/": []}
        if feed == "mix/list":
            self.batches["/aweme/v1/web/aweme/post/"] = []
        self.page.goto("https://www.douyin.com/" + path, wait_until="domcontentloaded", timeout=35000)
        self.page.wait_for_timeout(1800)
        self._verify()
        return next(iter(self.batches.values()))

    def _verify(self):
        deadline = time.monotonic() + 180
        while "验证码" in self.page.title() or self.page.locator("#captcha_container").is_visible():
            if not self.interactive or time.monotonic() > deadline:
                raise DouyinVerificationRequired("Mở quét thủ công để xác minh Douyin")
            self.page.wait_for_timeout(800)
        self.page.wait_for_timeout(400)

    def _wait(self, batches, index):
        for _ in range(20):
            if len(batches) > index:
                return batches[index]
            self._verify()
        raise DouyinFetchError("Douyin chưa trả dữ liệu. Hãy kiểm tra cookie hoặc xác minh.")

    def get(self, endpoint, **params):
        if endpoint in ("video", "video/related"):
            related = endpoint.endswith("/related")
            batches = self._open("video/" + params["aweme_id"], "aweme/related" if related else "aweme/detail")
            parse = parser.parse_related_posts if related else parser.parse_content
            return parse(self._wait(batches, 0), fetched_at=datetime.now(UTC)).model_dump()
        raise ValueError(endpoint)

    def mixes(self, user):
        batches = self._open("user/" + quote(user, safe=""), "mix/list")
        tab = self.page.get_by_text("合集", exact=True).first
        if not batches and tab.is_visible():
            tab.click(timeout=3000)
        if not batches:
            self._verify()
            if not batches and not tab.is_visible():
                return []
        seen, items = set(), []
        while True:
            batch = self._wait(batches, len(seen))
            page = parser.parse_author_mixes(batch)
            items.extend(m.model_dump() for m in page.items)
            if not page.has_more:
                return items
            if not page.cursor or page.cursor in seen:
                raise DouyinFetchError("Danh sách bộ chưa đủ, cursor bị thiếu hoặc lặp")
            seen.add(page.cursor)
            links = self.page.locator('a[href*="/collection/"]')
            if links.count():
                links.last.scroll_into_view_if_needed(timeout=4000)
            more = self.page.get_by_text("点击加载更多", exact=True).last
            if more.is_visible():
                more.click(timeout=4000)

    def author_samples(self):
        for batch in self.batches.get("/aweme/v1/web/aweme/post/", []):
            for item in batch.get("aweme_list") or []:
                yield dict(raw=item, title=item.get("desc") or "")

    def episodes(self, mix_id):
        self._open(f"collection/{mix_id}/1", "mix/aweme")
        links = self.page.locator('a[href*="/video/"]')
        more = self.page.get_by_text("点击加载更多", exact=True).last
        links.first.wait_for(state="attached", timeout=12000)
        posts = []
        while True:
            self._verify()
            cards = links.evaluate_all("els => els.map(e => [e.pathname, e.innerText])")
            current = list(cards_to_posts(mix_id, cards))
            if posts and not {p["content_id"] for p in current}.difference(p["content_id"] for p in posts):
                raise DouyinFetchError("Danh sách tập chưa đủ, trang bị lặp")
            posts.extend(current)
            if not more.is_visible():
                return numbered(mix_id, posts)
            more.click(timeout=5000)
            self.page.wait_for_timeout(1300)


class Discovery:
    def __init__(self, settings: AppSettings, work_dir: Path, interactive: bool = False):
        self.settings = settings
        self.work_dir = work_dir
        self.interactive = interactive

    @contextmanager
    def _source(self):
        if self.settings.dtk_url:
            with Dtk(self.settings.dtk_url, self.settings.dtk_key, self.work_dir) as api:
                yield api
            return
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=_find_playwright_chromium(),
                                         headless=not self.interactive)
            try:
                ctx = browser.new_context(locale="zh-CN")
                cookie = normalize_cookie_input(self.settings.douyin_cookie)
                if cookie:
                    ctx.add_cookies(_parse_cookie_header(cookie))
                yield Browser(ctx.new_page(), self.interactive)
            finally:
                browser.close()

    def discover(self, seed_id: str) -> list[dict]:
        if not seed_id.isdecimal():
            raise ValueError("Mã video Douyin không hợp lệ")
        found = {}
        with self._source() as source:
            related = source.get("video/related", aweme_id=seed_id, include_raw=True)["items"]
            authors = {}
            for post in related:
                author = post["author"]
                user = author.get("sec_uid") or author["uid"]
                mix = (post.get("raw") or {}).get("mix_info") or {}
                if user and FOOD.search(" ".join([post["title"], post.get("description") or "",
                                                    mix.get("mix_name") or "", author["nickname"]])):
                    authors[user] = author["nickname"]
                    if str(mix.get("mix_id")).isdecimal() and mix.get("mix_name"):
                        mid = str(mix["mix_id"])
                        found[mid] = dict(mix_id=mid, author_id=user, author=author["nickname"],
                                          title=mix["mix_name"], total=int((mix.get("statis") or {}).get("updated_to_episode") or 0))
            for user, name in authors.items():
                if isinstance(source, Browser):
                    mixes = source.mixes(user)
                else:
                    mixes = paginate(lambda cursor: source.get("user/mixes", sec_user_id=user,
                                                               **({"cursor": cursor} if cursor else {})))
                mixes = list(mixes)
                matches = set(found)
                for mix in mixes:
                    if FOOD.search(" ".join([mix.get("name") or "", mix.get("description") or ""])):
                        matches.add(str(mix["mix_id"]))
                if any(str(m["mix_id"]) not in matches for m in mixes):
                    samples = (source.author_samples() if isinstance(source, Browser)
                               else source.get("user/posts", sec_user_id=user, include_raw=True)["items"])
                    for sample in samples:
                        if FOOD.search(sample["title"] + (sample.get("description") or "")):
                            info = (sample.get("raw") or {}).get("mix_info") or {}
                            matches.add(str(info.get("mix_id")))
                for mix in mixes:
                    mid = str(mix.get("mix_id") or "")
                    title = mix.get("name") or ""
                    if mid.isdecimal() and title and mid in matches:
                        found[mid] = dict(mix_id=mid, author_id=user, author=name, title=title,
                                          total=int(mix.get("item_count") or 0))
        return sorted(found.values(), key=lambda row: (-row["total"], row["mix_id"]))

    def episodes(self, mix_id: str) -> list[dict]:
        if not mix_id.isdecimal():
            raise ValueError("Mã bộ Douyin không hợp lệ")
        with self._source() as source:
            if isinstance(source, Browser):
                return source.episodes(mix_id)
            return numbered(mix_id, paginate(lambda cursor: source.get(
                "mix/posts", mix_id=mix_id, include_raw=True, **({"cursor": cursor} if cursor else {}))))

    def download(self, douyin_id: str, dest: Path) -> DouyinVideoMeta:
        if not douyin_id.isdecimal():
            raise ValueError("Mã video Douyin không hợp lệ")
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp = dest.with_suffix(".part")
        try:
            with self._source() as source:
                post = source.get("video", aweme_id=douyin_id)
                if post["content_id"] != douyin_id or post.get("is_deleted") or post.get("is_private"):
                    raise DouyinFetchError("Video không còn khả dụng")
                media = post["media"]
                streams = [s for s in [media.get("video"), *media.get("streams", [])] if s]
                clean = [s for s in streams if not s.get("watermark") and s.get("url")]
                if not clean:
                    raise DouyinFetchError("Không có luồng video sạch")
                clean.sort(key=lambda s: ((s.get("width") or 0) * (s.get("height") or 0),
                                          s.get("bitrate") or 0, s.get("size_bytes") or 0), reverse=True)
                meta = DouyinVideoMeta(
                    douyin_id=douyin_id, title=post["title"], like_count=post["stats"].get("digg_count") or 0,
                    duration_sec=(post.get("duration_ms") or 0) / 1000,
                    cover_url=(media.get("covers") or [{}])[0].get("url", ""), video_url=clean[0]["url"])
                # The DTK downloader tries the primary stream first, then all alternates.
                if (isinstance(source, Dtk) and streams == clean and source.download(douyin_id, temp)):
                    temp.replace(dest)
                    return meta
                headers = {"User-Agent": DOUYIN_USER_AGENT, "Referer": "https://www.douyin.com/"}
                with httpx.Client(timeout=90) as client:
                    for stream in clean:
                        for url in dict.fromkeys([stream["url"], *stream.get("urls", [])]):
                            if download_direct_stream(client, url, headers, temp):
                                temp.replace(dest)
                                return meta.model_copy(update={"video_url": url})
                raise DouyinFetchError("Không tải được luồng video sạch")
        finally:
            temp.unlink(missing_ok=True)
