from typing import Literal

from pydantic import BaseModel, Field


class BlurBox(BaseModel):
    """Whether to blur the original captions. Where they are is read from the video, see CaptionBox."""

    enabled: bool = True


class CaptionBox(BaseModel):
    """Where one burned-in Chinese caption sits, and when."""

    start_sec: float
    end_sec: float
    x_pct: float
    y_pct: float
    w_pct: float
    h_pct: float
    color: str = ""  # the caption's text colour, "#RRGGBB"; empty when it could not be read
    role: str = ""  # what the vision judge says the text is (caption, title, label…); empty when not judged


class AppSettings(BaseModel):
    dtk_url: str = ""
    dtk_key: str = ""
    douyin_provider: str = "cookie"
    douyin_cookie: str = ""
    douyin_api_base_url: str = ""
    douyin_api_key: str = ""
    asr_provider: str = "faster_whisper"
    whisper_model: str = "paraformer-zh"
    translation_provider: str = "local"
    openai_api_key: str = ""
    gemini_api_key: str = ""
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    output_resolution: str = "1080p"  # "original" | "1080p" | "2160p"
    default_blur_box: BlurBox = Field(default_factory=BlurBox)
    subtitle_scale: float = Field(default=1.0, ge=0.6, le=1.8)  # times the standard size
    subtitle_color: str = Field(default="auto", pattern=r"^(auto|#[0-9A-Fa-f]{6})$")  # auto = the original caption's colour
    # A frosted card behind the subtitle: its darkness in percent (0 = no card), and how much it blurs the
    # picture behind it in px.
    subtitle_glass: int = Field(default=0, ge=0, le=95)
    subtitle_glass_blur: int = Field(default=28, ge=0, le=80)
    auto_scan_interval_hours: int = 0
    auto_edit: bool = False  # prepare and export every new library video unattended
    vision_judge: bool = True  # ask a local vision model what each on-screen text is
    vision_model: str = "qwen2.5vl:7b"
    output_dir: str = ""  # where exported videos go; empty = the app's own outputs folder


class Channel(BaseModel):
    id: int
    name: str
    profile_url: str
    min_likes: int = 50000
    max_duration_sec: int = 0
    next_cursor: str | None = None
    last_scanned_at: str | None = None


class DouyinVideoMeta(BaseModel):
    douyin_id: str
    title: str
    like_count: int
    duration_sec: float
    cover_url: str = ""
    video_url: str = ""
    video_mirrors: list[str] = []  # the same stream from Douyin's other hosts, tried after video_url
    width: int = 0  # 0 = unknown
    height: int = 0
    create_time: int = 0  # unix seconds it was posted, 0 = unknown
    author: str = ""
    music_title: str = ""  # the song attached on Douyin ("原声" for the video's own sound)
    music_author: str = ""


class ScreenNote(BaseModel):
    """Thai gloss for Chinese text seen in the picture (signs, b-roll captions)."""

    start_sec: float = Field(ge=0)
    end_sec: float
    zh_text: str
    th_text: str = ""
    # caption: Chinese text nobody says aloud, its Thai drawn in its place: x_pct, y_pct are its centre.
    # note: older scans only, a small gloss at the top whose y_pct is its top edge.
    kind: str = Field(default="note", pattern=r"^(note|caption)$")
    y_pct: float = Field(default=0.08, ge=0, le=1)
    color: str = ""  # caption only: the original text's colour
    x_pct: float = Field(default=0.5, ge=0, le=1)
    w_pct: float = Field(default=0.0, ge=0, le=1)  # the original text's width; 0 when unknown
    size: float = Field(default=0.0, ge=0, le=1)  # its character height, share of the short side; 0 when unknown
    h_pct: float = Field(default=0.0, ge=0, le=1)  # the original text block's height; 0 when unknown
    role: str = ""  # what the vision judge says the text is; empty when not judged
    # Where the Thai goes: on the original text, or just above or below it when that would cover hands or food.
    placement: str = Field(default="in_place", pattern=r"^(in_place|above|below)$")


class Video(BaseModel):
    id: int
    channel_id: int | None = None
    douyin_id: str
    title: str
    th_title: str = ""
    like_count: int
    duration_sec: float
    cover_url: str = ""
    video_url: str = ""
    width: int = 0
    height: int = 0
    notes: list[ScreenNote] = Field(default_factory=list)
    captions: list[CaptionBox] | None = None  # None = not scanned yet
    status: str = "new"
    raw_path: str | None = None
    no_vocals_path: str | None = None
    preview_frame_path: str | None = None
    output_path: str | None = None
    blur_box: BlurBox = Field(default_factory=BlurBox)
    # Off when the soundtrack is only music: the song's lyrics are not the video's words.
    speech_subtitles: bool = True
    subtitle_lang: Literal["th", "en", "vi"] = "th"  # Phim films are English; others Thai unless switched
    # Export frame: "9:16" fills to a Short, "original" keeps the source's frame, "" follows the language
    # (Thai Shorts 9:16, English films their own frame).
    aspect: Literal["", "9:16", "original"] = ""
    # Dubbing: the translated lines read aloud (Edge TTS) over the original sound, lowered under them.
    dub: bool = False
    dub_voice: str = ""  # "" = the language's first voice
    overflow_segment_ids: list[int] = Field(default_factory=list)
    created_at: str
    updated_at: str

    @property
    def vertical(self) -> bool:
        """Whether the export is filled to 9:16."""
        return self.aspect == "9:16" or (not self.aspect and self.subtitle_lang == "th")


class Segment(BaseModel):
    index: int
    start_sec: float
    end_sec: float
    zh_text: str
    th_text: str = ""
    estimated_overflow: bool = False
    max_recommended_chars: int = 0


class JobState(BaseModel):
    id: str
    video_id: int
    stage: str
    status: str = "queued"
    progress: int = 0
    step: str = ""
    error: str | None = None
    created_at: str
    updated_at: str
