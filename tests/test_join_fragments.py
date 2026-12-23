from backend.models import Segment
from backend.pipeline.screen_text import join_fragments


def _segs(*lines):
    return [Segment(index=i, start_sec=a, end_sec=b, zh_text=t) for i, (a, b, t) in enumerate(lines)]


def test_a_sentence_cut_across_two_subtitles_is_one_line_over_both():
    out = join_fragments(_segs((0, 1.5, "那你为什么"), (1.5, 3.0, "会出现在这里"), (3.2, 5.0, "我只是路过而已啊")))
    assert [(s.index, s.start_sec, s.end_sec, s.zh_text) for s in out] == [
        (0, 0, 3.0, "那你为什么会出现在这里"), (1, 3.2, 5.0, "我只是路过而已啊")]


def test_a_line_ending_a_sentence_a_pause_or_two_full_lines_stay_apart():
    apart = _segs((0, 2.0, "我说了不是我干的你还不信"), (2.0, 4.0, "你到底想怎么样才肯罢休"),  # both full
                  (4.0, 5.0, "站住！"), (5.0, 6.0, "我说了"),  # punctuation ends the first
                  (7.5, 8.5, "你给我"))  # 1.5 s after the one before
    assert [s.zh_text for s in join_fragments(apart)] == [
        "我说了不是我干的你还不信", "你到底想怎么样才肯罢休", "站住！", "我说了", "你给我"]


def test_a_joined_line_never_runs_past_seven_and_a_half_seconds_or_eighteen_characters():
    long_time = _segs((0, 4.0, "我们"), (4.0, 8.0, "走吧"))
    assert len(join_fragments(long_time)) == 2
    chain = _segs(*[(i, i + 1, "一二三四五") for i in range(5)])
    assert [s.zh_text for s in join_fragments(chain)] == ["一二三四五" * 3, "一二三四五" * 2]


def test_a_connective_at_the_end_joins_two_longer_lines():
    out = join_fragments(_segs((0, 2, "我本来想告诉你但"), (2, 4, "你一直都不在家里")))
    assert [s.zh_text for s in out] == ["我本来想告诉你但你一直都不在家里"]
