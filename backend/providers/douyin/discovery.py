"""Series discovery from DTK v5 or a local browser running Douyin's own pages."""
import json
import re
import time
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx
from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout

from backend.models import AppSettings, DouyinVideoMeta
from ._dtk5 import parser
from ._dtk5.errors import UpstreamChanged, UpstreamRiskControl
from .base import DouyinAuthError, DouyinFetchError, DouyinNoResults, DouyinVerificationRequired
from .cookie_provider import (
    CookieDouyinProvider, MOBILE_USER_AGENT, _IESDOUYIN_SHARE_VIDEO_URL, parse_iesdouyin_router_data,
    DOUYIN_USER_AGENT, _find_playwright_chromium, _parse_cookie_header,
    download_direct_stream, extract_aweme_id, normalize_cookie_input, parse_aweme_item, strip_watermark_url,
)
from .dtk import Dtk

# One Douyin search browser at a time: the Find page and Nhạc Trung share the cookie and the risk budget.
BROWSER_LOCK = threading.Lock()

FOOD = re.compile(r"美食|家常|厨|烹|做饭|食谱|菜|小吃|面食|面条|火锅|烧烤|炒|炖|蒸|焖|煎|凉拌|下饭|烘焙|甜品|早餐|晚餐|肉|豆腐|饺子|馄饨|米饭|卤味|探店")
# Phim bộ: AI short dramas and films (the English line).
FILM = re.compile(r"AI|短剧|短片|漫剧|动画|动漫|电影|剧场|科幻|仙侠|穿越|甜宠|霸总|霸道|逆袭|重生", re.IGNORECASE)
NOT_A_SERIES = "Video này không thuộc bộ phim nào. Hãy thêm nó ở Phim lẻ."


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


def verified_cards(mix_id, posts, batches):
    """The page path establishes ownership. Cross-check feed metadata when present."""
    rows = numbered(mix_id, posts)
    labels = {r["douyin_id"]: r["number"] for r in rows}
    for batch in batches:
        if parser.detect_risk_control(batch):
            raise DouyinVerificationRequired("Mở quét thủ công để xác minh Douyin")
        for item in batch.get("aweme_list") or []:
            video = str(item.get("aweme_id") or "")
            info = item.get("mix_info") or {}
            label = (info.get("statis") or {}).get("current_episode")
            if info.get("mix_id") and str(info["mix_id"]) != mix_id:
                raise DouyinFetchError("Danh sách tập không khớp bộ đã chọn")
            if video in labels and label and str(label) != str(labels[video]):
                raise DouyinFetchError(f"Số tập không khớp video {video}")
    return rows


def clean_url(url):
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and bool(parsed.hostname)
            and not re.search(r"playwm|watermark=(?:1|true)|(?:^|[?&])wm=1", unquote(url), re.I))


def share_post(video_id, detail):
    """Mobile shares often offer playwm only. Clean streams come first; failing
    those, the same address with play in place of playwm, which serves the
    video without the watermark (as the single-video download does)."""
    if (not detail or str(detail.get("aweme_id")) != video_id or detail.get("images")
            or detail.get("aweme_type") == 68):
        raise DouyinFetchError("Trang chia sẻ không khớp video Douyin")
    video = detail.get("video") or {}
    streams = []
    for gear in [video, *(video.get("bit_rate") or [])]:
        addr = gear.get("play_addr") or {}
        if addr.get("watermark") or gear.get("watermark"):
            continue
        urls = [url for url in addr.get("url_list") or [] if url and clean_url(url)]
        if urls:
            streams.append(dict(url=urls[0], urls=urls, width=addr.get("width") or video.get("width"),
                                height=addr.get("height") or video.get("height"),
                                bitrate=gear.get("bit_rate") if gear is not video else 0))
    if not streams:
        for gear in [video, *(video.get("bit_rate") or [])]:
            addr = gear.get("play_addr") or {}
            urls = [strip_watermark_url(url) for url in addr.get("url_list") or [] if url and "playwm" in url]
            urls = list(dict.fromkeys(url for url in urls if clean_url(url)))
            if urls:
                streams.append(dict(url=urls[0], urls=urls, width=addr.get("width") or video.get("width"),
                                    height=addr.get("height") or video.get("height"),
                                    bitrate=gear.get("bit_rate") if gear is not video else 0))
    if not streams:
        raise DouyinFetchError("Trang chia sẻ không có luồng video sạch")
    status = detail.get("status") or {}
    return dict(content_id=video_id, title=detail.get("desc") or "", stats=detail.get("statistics") or {},
                duration_ms=video.get("duration") or detail.get("duration"), media=dict(streams=streams),
                is_deleted=status.get("is_delete"), is_private=status.get("private_status"))


def public_video(video_id):
    response = httpx.get(_IESDOUYIN_SHARE_VIDEO_URL.format(aweme_id=video_id),
                         headers={"User-Agent": MOBILE_USER_AGENT}, follow_redirects=True, timeout=15)
    response.raise_for_status()
    if "验证码" in response.text[:1500] or "captcha" in response.url.path:
        raise DouyinVerificationRequired("Douyin yêu cầu xác minh")
    return share_post(video_id, parse_iesdouyin_router_data(response.text))


class Browser:
    def __init__(self, page, interactive):
        self.page = page
        self.interactive = interactive
        self.batches = {}
        page.on("response", self._observe)

    def _observe(self, response):
        url = urlsplit(response.url)
        path = url.path
        if (path == "/aweme/v1/web/aweme/detail/" and response.status == 200
                and url.hostname == "www.douyin.com" and self.expected[0] == "mix_id"):
            try:
                detail = response.json().get("aweme_detail") or {}
                if str((detail.get("mix_info") or {}).get("mix_id")) == self.expected[1]:
                    self.mix_videos.add(str(detail.get("aweme_id")))
            except (ValueError, AttributeError, BrowserError):
                pass
            return
        if path not in self.batches or response.status != 200:
            return
        key, value = self.expected
        if url.hostname != "www.douyin.com" or parse_qs(url.query).get(key) != [value]:
            return
        batch = self.batches[path]
        try:
            payload = response.json()
        except Exception:  # Response discarded during a redirect
            return
        if isinstance(payload, dict):
            batch.append(payload)

    def _check_page(self, kind, identifier):
        url = urlsplit(self.page.url)
        path = unquote(url.path).strip("/").split("/")
        # A collection link often redirects to its first episode.
        if (kind == "collection" and url.hostname == "www.douyin.com" and len(path) == 2
                and path[0] == "video" and path[1] in getattr(self, "mix_videos", set())
                and self.expected == ("mix_id", identifier)):
            return
        if (url.hostname != "www.douyin.com" or path[:2] != [kind, identifier]
                or (len(path) > 2 and kind != "collection")):
            raise DouyinFetchError("Douyin đã chuyển hướng sang nguồn khác. Hãy quét lại.")

    def _open(self, path, feed):
        kind, identifier, *_ = path.split("/")
        self.mix_videos = set()
        self.expected = ({"user": "sec_user_id", "video": "aweme_id", "collection": "mix_id"}[kind],
                         unquote(identifier))
        self.batches = {f"/aweme/v1/web/{feed}/": []}
        if feed == "mix/list":
            self.batches["/aweme/v1/web/aweme/post/"] = []
        self.page.goto("https://www.douyin.com/" + path, wait_until="domcontentloaded", timeout=35000)
        self.page.wait_for_timeout(1800)
        self._verify()
        if kind == "collection":
            for _ in range(20):
                if self.mix_videos or "/collection/" in self.page.url:
                    break
                self.page.wait_for_timeout(300)
        self._check_page(kind, unquote(identifier))
        return next(iter(self.batches.values()))

    def _verify(self):
        deadline = time.monotonic() + 180
        while (any(word in self.page.title() for word in ("验证码", "安全验证"))
               or self.page.locator('#captcha_container, iframe[src*="captcha"]').first.is_visible()):
            if not self.interactive or time.monotonic() > deadline:
                raise DouyinVerificationRequired("Mở quét thủ công để xác minh Douyin")
            self.page.wait_for_timeout(800)
        self.page.wait_for_timeout(400)

    def _wait(self, batches, index):
        for _ in range(35):
            kind = {"aweme_id": "video", "sec_user_id": "user", "mix_id": "collection"}[self.expected[0]]
            self._check_page(kind, self.expected[1])
            if len(batches) > index:
                if parser.detect_risk_control(batches[index]):
                    raise DouyinVerificationRequired("Mở quét thủ công để xác minh Douyin")
                return batches[index]
            self._verify()
        raise DouyinFetchError("Douyin chưa trả dữ liệu. Hãy kiểm tra cookie hoặc xác minh.")

    def get(self, endpoint, **params):
        if endpoint in ("video", "video/related"):
            related = endpoint.endswith("/related")
            video = params["aweme_id"]
            try:
                batches = self._open("video/" + video, "aweme/related" if related else "aweme/detail")
                batch = self._wait(batches, 0)
            except (DouyinFetchError, BrowserTimeout):
                if related:
                    raise
                self._verify()
                return public_video(video)
            self._check_page("video", video)
            parse = parser.parse_related_posts if related else parser.parse_content
            return parse(batch, fetched_at=datetime.now(UTC)).model_dump()
        raise ValueError(endpoint)

    def mixes(self, user):
        batches = self._open("user/" + quote(user, safe=""), "mix/list")
        tab = self.page.get_by_text("合集", exact=True).first
        for _ in range(25):
            self._verify()
            self._check_page("user", user)
            if batches:
                break
            if tab.is_visible():
                tab.click(timeout=4000)
                break
        else:
            return []
        seen = set()
        while True:
            batch = self._wait(batches, len(seen))
            self._check_page("user", user)
            page = parser.parse_author_mixes(batch)
            yield from (m.model_dump() for m in page.items)
            if not page.has_more:
                return
            if not page.cursor or page.cursor in seen:
                raise DouyinFetchError("Danh sách bộ chưa đủ, cursor bị thiếu hoặc lặp")
            seen.add(page.cursor)
            links = self.page.locator('a[href*="/collection/"]')
            if links.count():
                links.last.scroll_into_view_if_needed(timeout=4000)
            more = self.page.get_by_text("点击加载更多", exact=True).last
            if more.is_visible():
                more.click(timeout=4000)

    def search(self, keyword, limit=30, days=0):
        """Videos Douyin's own search page returns for a Chinese keyword. days (7 or 30) asks for videos
        posted within that many days, most liked first; Douyin may ignore it, so callers filter again."""
        self.expected = ("keyword", keyword)
        self.batches = {"/aweme/v1/web/search/item/": [], "/aweme/v1/web/general/search/single/": []}
        recent = f"&publish_time={days}&sort_type=1" if days in (7, 30) else ""
        self.page.goto(f"https://www.douyin.com/search/{quote(keyword, safe='')}?type=video{recent}",
                       wait_until="domcontentloaded", timeout=35000)
        found, idle = {}, 0
        # Give a person time to sign in. _verify() separately waits for the CAPTCHA.
        for _ in range(400 if self.interactive else 35):
            self._verify()
            before = len(found)
            for batch in (b for batches in self.batches.values() for b in batches):
                if parser.detect_risk_control(batch):
                    raise DouyinVerificationRequired("Douyin yêu cầu xác minh khi tìm kiếm")
                rows = batch.get("data") or batch.get("aweme_list") or []
                for row in rows if isinstance(rows, list) else []:
                    meta = parse_aweme_item(row.get("aweme_info") or row) if isinstance(row, dict) else None
                    if meta:
                        found[meta.douyin_id] = meta
            idle = 0 if len(found) > before else idle + 1
            if len(found) >= limit or (found and idle > 10):
                break
            self.page.mouse.wheel(0, 3000)
        if not found:
            # The page can render cards without a readable feed response.
            links = self.page.locator('a[href*="/video/"]').evaluate_all("els => els.map(e => e.pathname)")
            for video in list(dict.fromkeys(extract_aweme_id(link) for link in links))[:15]:
                try:
                    response = httpx.get(_IESDOUYIN_SHARE_VIDEO_URL.format(aweme_id=video),
                                         headers={"User-Agent": MOBILE_USER_AGENT}, follow_redirects=True, timeout=15)
                except httpx.HTTPError:
                    continue
                meta = parse_aweme_item(parse_iesdouyin_router_data(response.text) or {})
                if meta:
                    found[meta.douyin_id] = meta
        if not found:
            raise DouyinNoResults(
                f"Douyin không trả kết quả cho “{keyword}”. Có thể Douyin đòi đăng nhập hoặc xác minh.")
        return list(found.values())[:limit]

    def author_samples(self):
        for batch in self.batches.get("/aweme/v1/web/aweme/post/", []):
            for item in batch.get("aweme_list") or []:
                yield dict(raw=item, title=item.get("desc") or "")

    def api_episodes(self, mix_id):
        return _api_episodes(self.page, mix_id)

    def episodes(self, mix_id):
        batches = self._open(f"collection/{mix_id}/1", "mix/aweme")
        links = self.page.locator('a[href*="/video/"]')
        more = self.page.get_by_text("点击加载更多", exact=True).last
        links.first.wait_for(state="attached", timeout=12000)
        posts = []
        while True:
            self._verify()
            self._check_page("collection", mix_id)
            cards = links.evaluate_all("els => els.map(e => [e.pathname, e.innerText])")
            current = list(cards_to_posts(mix_id, cards))
            if posts and not {p["content_id"] for p in current}.difference(p["content_id"] for p in posts):
                raise DouyinFetchError("Danh sách tập chưa đủ, trang bị lặp")
            posts.extend(current)
            if not more.is_visible():
                return verified_cards(mix_id, posts, batches)
            more.click(timeout=5000)
            self.page.wait_for_timeout(1300)


_IN_PAGE_MIX = """([mix, cursor]) => new Promise((done) => {
  const q = new URLSearchParams({device_platform: 'webapp', aid: '6383', channel: 'channel_pc_web',
                                 mix_id: mix, cursor: String(cursor), count: '20'});
  const xhr = new XMLHttpRequest();  // Douyin's page signs its own XHR requests
  xhr.open('GET', '/aweme/v1/web/mix/aweme/?' + q.toString());
  xhr.withCredentials = true;
  xhr.onload = () => done(xhr.responseText || '');
  xhr.onerror = () => done('');
  xhr.send();
})"""


def _api_episodes(page, mix_id):
    """A collection's episodes asked for from inside a douyin.com page, which signs the request."""
    if urlsplit(page.url).hostname != "www.douyin.com":
        page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=35000)
    items, cursor = [], 0
    for _ in range(60):
        text = page.evaluate(_IN_PAGE_MIX, [mix_id, cursor]) or ""
        try:
            payload = json.loads(text) if text.strip() else None
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise DouyinFetchError("Douyin không trả danh sách tập qua trình duyệt.")
        if parser.detect_risk_control(payload):
            raise DouyinVerificationRequired("Mở quét thủ công để xác minh Douyin")
        if payload.get("status_code") not in (0, None):
            raise DouyinFetchError(f"Douyin không trả danh sách tập qua trình duyệt (mã {payload.get('status_code')}).")
        for item in payload.get("aweme_list") or []:
            status = item.get("status") or {}
            items.append(dict(content_id=str(item.get("aweme_id") or ""), title=item.get("desc") or "", raw=item,
                              is_deleted=status.get("is_delete"), is_private=status.get("private_status")))
        following = payload.get("cursor")
        if not payload.get("has_more") or following in (None, cursor):
            break
        cursor = following
    return items


class Discovery:
    def __init__(self, settings: AppSettings, work_dir: Path, interactive: bool = False):
        self.warning = ""
        self.settings = settings
        self.work_dir = work_dir
        self.interactive = interactive

    @contextmanager
    def _source(self):
        if self.settings.dtk_url:
            with Dtk(self.settings.dtk_url, self.settings.dtk_key, self.work_dir) as api:
                yield api
            return
        with self._browser() as browser:
            yield browser

    @contextmanager
    def _browser(self):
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

    def search(self, keyword: str) -> list[DouyinVideoMeta]:
        try:
            with BROWSER_LOCK, self._browser() as browser:
                return browser.search(keyword)
        except BrowserError as exc:
            raise DouyinFetchError("Chưa mở được trang tìm kiếm Douyin. Hãy thử lại.") from exc

    def search_many(
        self, keywords: list[str], days: int, limit: int = 30, budget_sec: float = 600, clock=time.monotonic,
    ) -> tuple[dict[str, list[DouyinVideoMeta]], list[str], str]:
        """Each keyword in turn in one browser: (results per keyword, keywords not searched, problem).
        Stops at a verification wall, a browser failure, two empty keywords in a row, or once
        budget_sec has passed, keeping what was found."""
        found: dict[str, list[DouyinVideoMeta]] = {}
        problems: list[str] = []
        empty: list[str] = []
        started = clock()
        with BROWSER_LOCK:
            try:
                with self._browser() as browser:
                    for i, keyword in enumerate(keywords):
                        if clock() - started >= budget_sec:
                            problems.append("Hết giờ tìm.")
                            return found, keywords[i:], " ".join(problems)
                        try:
                            found[keyword] = browser.search(keyword, limit, days)
                            empty.clear()
                        except DouyinNoResults as exc:
                            if empty:
                                problems.append(str(exc))
                                return found, keywords[i:], " ".join(problems)
                            empty.append(keyword)
                            problems.append(f"Không có kết quả cho “{keyword}”.")
                        except BrowserError:
                            problems.append(f"Trang Douyin bị lỗi khi tìm “{keyword}”. Hãy thử lại sau.")
                            return found, keywords[i:], " ".join(problems)
                        except DouyinVerificationRequired as exc:
                            problems.append(str(exc))
                            return found, keywords[i:], " ".join(problems)
                        except DouyinFetchError as exc:
                            problems.append(f"“{keyword}”: {exc}")
            except BrowserError as exc:
                raise DouyinFetchError("Chưa mở được trang tìm kiếm Douyin. Hãy thử lại.") from exc
        return found, [], " ".join(problems)

    def discover(self, seed_id: str, film: bool = False) -> list[dict]:
        """Collections near a seed video: food series for Series, or (film) the seed's own
        collection first, then AI films nearby, for Phim bộ."""
        if not seed_id.isdecimal():
            raise ValueError("Mã video Douyin không hợp lệ")
        self.warning = ""
        topic = FILM if film else FOOD
        found = {}
        authors = {}
        with self._source() as source:
            if film:
                self._own_collection(source, seed_id, found, authors)
                try:
                    related = source.get("video/related", aweme_id=seed_id, include_raw=True)["items"]
                except (DouyinFetchError, BrowserError, BrowserTimeout, UpstreamChanged, httpx.HTTPError) as exc:
                    related, self.warning = [], str(exc)  # the pasted episode's own collection still counts
            else:
                related = source.get("video/related", aweme_id=seed_id, include_raw=True)["items"]
            for post in related:
                author = post["author"]
                user = author.get("sec_uid") or author["uid"]
                mix = (post.get("raw") or {}).get("mix_info") or {}
                if user and topic.search(" ".join([post["title"], post.get("description") or "",
                                                    mix.get("mix_name") or "", author["nickname"]])):
                    authors[user] = author["nickname"]
                    if str(mix.get("mix_id")).isdecimal() and mix.get("mix_name"):
                        mid = str(mix["mix_id"])
                        found[mid] = dict(mix_id=mid, author_id=user, author=author["nickname"],
                                          title=mix["mix_name"], total=int((mix.get("statis") or {}).get("updated_to_episode") or 0))
            failures = []
            for user, name in authors.items():
                try:
                    self._add_mixes(source, user, name, found, topic)
                except (DouyinFetchError, BrowserError, UpstreamChanged, httpx.HTTPError) as exc:
                    failures.append(exc)
                    if any(code in str(exc) for code in ("RATE_LIMITED", "UPSTREAM_RISK_CONTROL")):
                        break
                except (DouyinVerificationRequired, UpstreamRiskControl) as exc:
                    failures.append(exc)
                    break
            if failures:
                self.warning = " ".join(filter(None, [self.warning, str(failures[-1])]))
                if not found:
                    raise failures[-1]
        first = next(iter(found), None) if film else None  # the pasted episode's own collection leads
        return sorted(found.values(), key=lambda row: (row["mix_id"] != first, -row["total"], row["mix_id"]))

    @staticmethod
    def _own_collection(source, seed_id, found, authors):
        """The pasted episode's own collection and author; a video in no collection is refused."""
        video = source.get("video", aweme_id=seed_id, include_raw=True)
        raw = video.get("raw")
        if raw is None:  # Douyin's share-page fallback says nothing about collections
            raise DouyinFetchError("Chưa đọc được video này trên Douyin. Hãy thử lại hoặc bật xác minh.")
        mix = raw.get("mix_info") or {}
        if not (str(mix.get("mix_id")).isdecimal() and mix.get("mix_name")):
            raise ValueError(NOT_A_SERIES)
        author = video.get("author") or {}
        user = author.get("sec_uid") or author.get("uid") or ""
        mid = str(mix["mix_id"])
        found[mid] = dict(mix_id=mid, author_id=user, author=author.get("nickname") or "", title=mix["mix_name"],
                          total=int((mix.get("statis") or {}).get("updated_to_episode") or 0))
        if user:
            authors[user] = author.get("nickname") or ""

    @staticmethod
    def _add_mixes(source, user, name, found, topic=FOOD):
        if isinstance(source, Browser):
            mixes = source.mixes(user)
        else:
            mixes = paginate(lambda cursor: source.get("user/mixes", sec_user_id=user,
                                                       **({"cursor": cursor} if cursor else {})))
        def register(mix):
            mid = str(mix["mix_id"])
            found[mid] = dict(mix_id=mid, author_id=user, author=name, title=mix["name"],
                              total=int(mix.get("item_count") or found.get(mid, {}).get("total") or 0))

        pending = {}
        for mix in mixes:
            mid = str(mix.get("mix_id") or "")
            if not mid.isdecimal() or not mix.get("name") or mix.get("owner_id") not in (None, user):
                continue
            if mid in found or topic.search(mix["name"] + (mix.get("description") or "")):
                register(mix)
            else:
                pending[mid] = mix
        if pending:
            samples = (source.author_samples() if isinstance(source, Browser)
                       else source.get("user/posts", sec_user_id=user, include_raw=True)["items"])
            for sample in samples:
                info = (sample.get("raw") or {}).get("mix_info") or {}
                mid = str(info.get("mix_id"))
                if mid in pending and topic.search(sample["title"] + (sample.get("description") or "")):
                    register(pending[mid])

    def episodes(self, mix_id: str) -> list[dict]:
        if not mix_id.isdecimal():
            raise ValueError("Mã bộ Douyin không hợp lệ")
        with self._source() as source:
            if isinstance(source, Browser):
                try:
                    return source.episodes(mix_id)
                except (DouyinFetchError, BrowserError, BrowserTimeout) as exc:
                    # Douyin may send a collection page elsewhere (a jingxuan?modal_id= player): ask its
                    # web API from inside the page, which signs the request, then with the cookie.
                    problems = [str(exc) or type(exc).__name__]
                    try:
                        return numbered(mix_id, source.api_episodes(mix_id))
                    except (DouyinFetchError, BrowserError, BrowserTimeout) as in_page:
                        problems.append(f"Hỏi qua trình duyệt: {in_page}")
                    # With no login cookie this asks as a visitor (guest ttwid).
                    cookie = normalize_cookie_input(self.settings.douyin_cookie)
                    try:
                        return numbered(mix_id, CookieDouyinProvider(cookie=cookie).mix_episodes(mix_id))
                    except (DouyinFetchError, DouyinAuthError, httpx.HTTPError) as api:
                        problems.append(f"Hỏi {'bằng cookie' if cookie else 'không đăng nhập'}: {api}")
                    raise DouyinFetchError(" ".join(problems)) from exc
            return numbered(mix_id, paginate(lambda cursor: source.get(
                "mix/posts", mix_id=mix_id, include_raw=True, **({"cursor": cursor} if cursor else {}))))

    def download(self, douyin_id: str, dest: Path, on_progress=None) -> DouyinVideoMeta:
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
                clean = [s for s in streams if not s.get("watermark") and s.get("url")
                         and clean_url(s["url"])]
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
                            if clean_url(url) and download_direct_stream(client, url, headers, temp, on_progress=on_progress):
                                temp.replace(dest)
                                return meta.model_copy(update={"video_url": url})
                raise DouyinFetchError("Không tải được luồng video sạch")
        finally:
            temp.unlink(missing_ok=True)
