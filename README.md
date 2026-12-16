# Douyin → Thai Subtitle Studio

Ứng dụng chạy cục bộ giúp tải video Douyin (không watermark, hỗ trợ 16:9 & 9:16), nhận dạng lời thoại tiếng Trung chuẩn bằng **Alibaba FunASR Paraformer-zh**, **SenseVoice ONNX (`sherpa-onnx`)**, hoặc **Whisper `large-v3`**, chuẩn hóa Giản thể đầy đủ bằng **OpenCC**, dịch phụ đề tiếng Thái (offline qua **Hy-MT3 MLX** trên Mac hoặc **Ollama GGUF `qwen2.5:7b` / `hunyuan-mt`** trên Windows, hoặc **Google Gemini / OpenAI / Google Translate**) và xuất video giữ nguyên âm thanh gốc.

## Chạy nhanh trên Windows (1 click — file `.exe`)

Không cần tự cài Python hay Node.js.

1. Tải file **`DouyinThaiSubtitles.exe`** mới nhất tại mục **Releases** trên GitHub và nháy đúp chạy.
   - Lần đầu chạy, app tự cài `uv` (Python 3.12), `FFmpeg`, toàn bộ thư viện AI (`FunASR`, `sherpa-onnx`, `OpenCC`, `Faster-Whisper`) và `Chromium`, rồi tự mở trình duyệt tại `http://127.0.0.1:8000`.
   - Từ lần thứ 2 trở đi, nháy đúp `.exe` là mở app ngay.
2. Mở tab **Cài đặt** để dán Cookie Douyin.
   - **Nhận dạng tiếng Trung:** Chọn **FunASR Paraformer-zh** (chuẩn nhất) hoặc **SenseVoice ONNX** (siêu nhẹ & nhanh trên Windows).
   - **Dịch Trung → Thái trên Windows:** Dùng **Google Translate** (sẵn ngay), **Ollama GGUF** (offline, cài [Ollama](https://ollama.com) rồi chạy `ollama pull qwen2.5:7b`), hoặc dán API key **Gemini / OpenAI**.

## Chạy trên macOS (Apple Silicon)

Nháy đúp file **`start.command`** (hỗ trợ sẵn GPU MLX cho Whisper `large-v3` và dịch offline `Hunyuan-MT3-1.8B-8bit-MLX`).
