"""Fetch the speech models and load the OCR once, so the first video does not wait for downloads.

Run as `python -m backend.warmup`. Prints `PROGRESS <0..1> <message>` per step for the launcher, and
`ERROR <message>` as the last line (exit code 1) if a step fails.
"""

import sys
from typing import TextIO

_MODELS = (
    ("paraformer-zh", "Đang tải mô hình nhận giọng nói"),
    ("fsmn-vad", "Đang tải mô hình tách đoạn nói"),
    ("ct-punc", "Đang tải mô hình đặt dấu câu"),
)


def main(argv: list[str] | None = None, out: TextIO = sys.stdout) -> int:
    from backend.pipeline import screen_text
    from backend.providers.ai import asr

    steps = [(message, lambda alias=alias: asr._funasr_model_dir(alias)) for alias, message in _MODELS]
    steps.append(("Đang nạp bộ đọc chữ (OCR)", lambda: screen_text._engine()))
    try:
        for i, (message, run) in enumerate(steps, start=1):
            print(f"PROGRESS {i / len(steps)} {message}", file=out, flush=True)
            run()
    except Exception as exc:
        print("ERROR " + " ".join(str(exc).split()), file=out, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
