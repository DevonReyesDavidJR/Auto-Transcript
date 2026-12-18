"""Nhạc Trung: Chinese file names and the AI label for music videos found on Douyin."""
from pathlib import Path
import re
import unicodedata

from backend.models import DouyinVideoMeta

# Capital "AI" as a word of its own (AI翻唱, 某AI), not inside one (MAIN STAGE). Lower-case "ai" is
# pinyin as often as not (wo ai ni), so it counts only right before a music word (#ai翻唱, ai cover).
_AI = re.compile(r"(?<![A-Za-z])(?:AI|ＡＩ)(?![A-Za-z])|人工智能"
                 r"|(?<![A-Za-z])(?i:ai)\s*(?:翻唱|歌|音乐|演唱|生成|版|(?i:cover))")
_ORIGINAL_SOUND = re.compile(r"^\s*$|原声|original sound", re.I)
_CONCERT = re.compile(r"演唱会")
_LIVE = re.compile(r"现场|live|音乐节|乐队现场", re.I)
_COVER = re.compile(r"翻唱|cover", re.I)
_TAGS = re.compile(r"[#@]\S+")
_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def is_ai(meta: DouyinVideoMeta) -> bool:
    """Whether the video says it is AI music: its title, hashtags or attached song mention AI."""
    return any(_AI.search(text) for text in (meta.title, meta.music_title, meta.music_author))


def _clean(text: str, limit: int = 40) -> str:
    """The title without hashtags, @mentions, emoji and symbols."""
    text = _TAGS.sub(" ", text)
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] in "LNZ" or ch in "《》()（）-·'&")
    return re.sub(r"\s+", " ", text).strip()[:limit].strip()


def music_name(meta: DouyinVideoMeta, keyword: str) -> str:
    """`歌手 - 歌名（现场）`, `AI翻唱 - 歌手 - 歌名`; never empty. No extension."""
    if _ORIGINAL_SOUND.search(meta.music_title):
        song, singer = _clean(meta.title), meta.author.strip()
    else:
        song, singer = _clean(meta.music_title), _clean(meta.music_author)
    if not song:
        return f"抖音 {meta.douyin_id}"
    name = f"{singer} - {song}" if singer and singer != song else song
    said = f"{meta.title} {keyword}"
    if is_ai(meta):
        return ("AI翻唱 - " if _COVER.search(said) else "AI歌曲 - ") + name
    if _CONCERT.search(said):
        return name + "（演唱会现场）"
    if _LIVE.search(said):
        return name + "（现场）"
    return name


def safe_filename(name: str, limit: int = 80) -> str:
    """A name Windows and macOS both accept."""
    name = re.sub(r"\s+", " ", _ILLEGAL.sub(" ", name)).strip()[:limit]
    return name.rstrip(". ").strip() or "video"


def unique_path(folder: Path, name: str) -> Path:
    """folder/name.mp4, or name (2).mp4, (3)… when taken."""
    path = folder / f"{name}.mp4"
    n = 2
    while path.exists():
        path = folder / f"{name} ({n}).mp4"
        n += 1
    return path
