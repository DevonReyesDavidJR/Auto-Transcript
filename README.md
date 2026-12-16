# Douyin → Thai Subtitle Studio

Ứng dụng chạy cục bộ giúp tải video Douyin (không watermark, hỗ trợ 16:9 & 9:16), nhận dạng lời thoại tiếng Trung chuẩn bằng **Alibaba FunASR Paraformer-zh + OpenCC** (hoặc **Whisper large-v3**), dịch phụ đề tiếng Thái và xuất video giữ nguyên âm thanh gốc.

## Chạy nhanh trên Windows (1 click — tự cài mọi thứ)

Không cần tự cài Python hay Node.js.

1. Bấm **Code → Download ZIP** trên GitHub rồi giải nén (hoặc `git clone https://github.com/DevonReyesDavidJR/Auto-Transcript.git`).
2. Nháy đúp file **`start.bat`**.
   - Lần đầu chạy, `start.bat` sẽ **tự động cài `uv` (kèm Python 3.12), `FFmpeg`, toàn bộ thư viện AI và `Chromium`**, sau đó tự mở trình duyệt tại `http://127.0.0.1:8000`.
   - Từ lần thứ 2 trở đi, app khởi động ngay trong vài giây.
3. Mở tab **Cài đặt** để dán Cookie Douyin (và chọn Google Translate miễn phí hoặc nhập API key Gemini/OpenAI nếu muốn).

## Chạy trên macOS (Apple Silicon)

Nháy đúp file **`start.command`** (hỗ trợ sẵn GPU MLX cho Whisper `large-v3` và dịch offline `Hunyuan-MT3-1.8B-8bit-MLX`).
