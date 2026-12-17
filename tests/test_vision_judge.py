from backend.models import AppSettings, CaptionBox, ScreenNote


def test_old_saved_notes_and_boxes_still_load():
    note = ScreenNote.model_validate({"start_sec": 0, "end_sec": 1, "zh_text": "字"})
    assert (note.role, note.placement, note.h_pct) == ("", "in_place", 0)
    box = CaptionBox.model_validate(dict(start_sec=0, end_sec=1, x_pct=0, y_pct=0, w_pct=0.1, h_pct=0.1))
    assert box.role == ""
    settings = AppSettings()
    assert settings.vision_judge is True and settings.vision_model == "qwen2.5vl:7b"
