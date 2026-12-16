from pydantic import BaseModel, Field


class BlurBox(BaseModel):
    enabled: bool = True
    x_pct: float = 0.05
    y_pct: float = 0.72
    w_pct: float = 0.90
    h_pct: float = 0.14


# macOS ships one Thai voice, so the other choices shift its pitch.
THAI_VOICES = {"Kanya": 1.0, "Kanya trầm": 0.8, "Kanya cao": 1.15}
# Microsoft's free online voices: the Thai lines leave the Mac only while one of these is selected.
EDGE_VOICES = ("th-TH-PremwadeeNeural", "th-TH-NiwatNeural")


class AppSettings(BaseModel):
    dtk_url: str = ""
    dtk_key: str = ""
    douyin_provider: str = "cookie"
    douyin_cookie: str = ""
    douyin_api_base_url: str = ""
    douyin_api_key: str = ""
    asr_provider: str = "faster_whisper"
    whisper_model: str = "medium"
    translation_provider: str = "local"
    tts_provider: str = "local"
    tts_voice: str = "Kanya"
    openai_api_key: str = ""
    gemini_api_key: str = ""
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    ducking_db: float = -12.0
    output_resolution: str = "1080p"  # "original" | "1080p" | "2160p"
    default_blur_box: BlurBox = Field(default_factory=BlurBox)
    auto_scan_interval_hours: int = 0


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
    status: str = "new"
    raw_path: str | None = None
    no_vocals_path: str | None = None
    preview_frame_path: str | None = None
    output_path: str | None = None
    blur_box: BlurBox = Field(default_factory=BlurBox)
    overflow_segment_ids: list[int] = Field(default_factory=list)
    created_at: str
    updated_at: str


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


class TimingPlan(BaseModel):
    segment_index: int
    start_sec: float
    end_sec: float
    available_sec: float
    tts_duration_sec: float = 0.0
    tempo: float = 1.0
    overflow: bool = False
