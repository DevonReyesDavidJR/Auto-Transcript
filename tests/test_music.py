from backend.models import DouyinVideoMeta
from backend.music import music_name, safe_filename, unique_path


def meta(title="", music_title="", music_author="", author="", douyin_id="7"):
    return DouyinVideoMeta(douyin_id=douyin_id, title=title, like_count=0, duration_sec=60,
                           music_title=music_title, music_author=music_author, author=author)


def test_live_song_named_singer_song_kind():
    assert music_name(meta(music_title="大鱼", music_author="周深", title="周深演唱会 #现场"), "演唱会") == "周深 - 大鱼（演唱会现场）"


def test_original_sound_falls_back_to_clean_title():
    m = meta(music_title="@小王创作的原声", author="小王", title="晴天 现场版 #周杰伦 @某人 🎤")
    assert music_name(m, "现场") == "小王 - 晴天 现场版（现场）"


def test_ai_music_gets_no_label():
    m = meta(music_title="晴天", music_author="孙燕姿", title="AI孙燕姿翻唱《晴天》")
    assert music_name(m, "AI翻唱") == "孙燕姿 - 晴天"


def test_plain_song_has_no_kind():
    assert music_name(meta(music_title="晴天", music_author="周杰伦", title="好听"), "热歌") == "周杰伦 - 晴天"


def test_singer_equal_to_song_is_not_repeated():
    assert music_name(meta(music_title="周深", music_author="周深"), "热歌") == "周深"


def test_name_never_empty():
    assert music_name(meta(title="#热歌 🎵", music_title="原声"), "热歌") == "抖音 7"


def test_name_is_a_safe_file_name():
    n = safe_filename('a/b\\c:d*e?f"g<h>i|j' + "长" * 200)
    assert not set('/\\:*?"<>|') & set(n) and len(n) <= 80
    assert safe_filename("  . ") == "video"


def test_unique_path_numbers_clashes(tmp_path):
    (tmp_path / "x.mp4").touch()
    assert unique_path(tmp_path, "x").name == "x (2).mp4"
    (tmp_path / "x (2).mp4").touch()
    assert unique_path(tmp_path, "x").name == "x (3).mp4"

