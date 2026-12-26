import { useEffect, useState } from 'react'
import type { CSSProperties, FormEvent } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Loader2,
  Save,
  ShieldCheck,
  Sliders,
  Type,
  Wifi,
} from 'lucide-react'
import { api } from '../api'
import type { AppSettings, LegacyLocation, OutputFolder, UpdateStatus, VisionJudgeCheck } from '../api'
import { PRESET_COLORS, subtitleTextStyle } from '../components/SubtitleStyle'
import { ComponentsSection } from '../components/ComponentsSection'
import { DownloadBar, UPDATE_EVENT } from '../components/UpdateBanner'
import { askConfirm } from '../components/confirm'

/** What the preview shows when the colour follows the original captions: a typical yellow Douyin caption. */
const AUTO_EXAMPLE = '#F7E912'

type SettingsTab = 'basic' | 'ai' | 'auto'

const TABS: [SettingsTab, string][] = [
  ['basic', 'Cơ bản'],
  ['ai', 'AI & mô hình'],
  ['auto', 'Tự động & xuất'],
]

export function SettingsPage() {
  const [settings, setSettings] = useState<AppSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [testingCookie, setTestingCookie] = useState(false)

  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [cookieStatus, setCookieStatus] = useState<{ ok: boolean; text: string } | null>(null)
  const [tab, setTab] = useState<SettingsTab>('basic')

  useEffect(() => {
    let cancelled = false
    async function load() {
      setLoading(true)
      try {
        const data = await api.getSettings()
        if (!cancelled) setSettings(data)
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Không thể tải cấu hình.')
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [])

  function updateField<K extends keyof AppSettings>(key: K, value: AppSettings[K]) {
    setSettings((prev) => (prev ? { ...prev, [key]: value } : prev))
  }

  async function handleTestConnection() {
    if (!settings) return
    setTestingCookie(true)
    setCookieStatus(null)
    setError(null)
    try {
      const res = await api.testDouyinCookie({
        douyin_provider: settings.douyin_provider,
        douyin_cookie: settings.douyin_cookie,
        douyin_api_base_url: settings.douyin_api_base_url,
        douyin_api_key: settings.douyin_api_key,
      })
      setCookieStatus({
        ok: res.ok,
        text: res.ok
          ? 'Kết nối Douyin thành công!'
          : 'Kết nối thất bại. Hãy kiểm tra lại Cookie hoặc API key.',
      })
    } catch (err) {
      setCookieStatus({
        ok: false,
        text: err instanceof Error ? err.message : 'Kiểm tra kết nối thất bại.',
      })
    } finally {
      setTestingCookie(false)
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (!settings) return
    setSaving(true)
    setError(null)
    setNotice(null)
    try {
      const saved = await api.updateSettings(settings)
      setSettings(saved)
      setNotice('Đã lưu toàn bộ cài đặt vào máy cục bộ.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể lưu cài đặt.')
    } finally {
      setSaving(false)
    }
  }

  if (loading || !settings) {
    return (
      <div className="flex items-center justify-center gap-2 py-20 text-sm text-slate-400">
        <Loader2 className="h-5 w-5 animate-spin" />
        <span>Đang tải cài đặt...</span>
      </div>
    )
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      {/* Header: tabs and the one save button, kept in view */}
      <div className="sticky top-0 z-20 -mx-1 flex flex-wrap items-center gap-3 rounded-xl border border-white/[0.08] bg-panel/95 px-4 py-3 backdrop-blur">
        <h1 className="text-lg font-semibold tracking-tight text-zinc-50">Cài đặt</h1>
        <div className="inline-flex rounded-lg border border-white/[0.1] bg-canvas p-0.5" role="tablist" aria-label="Nhóm cài đặt">
          {TABS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              onClick={() => setTab(key)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 ${
                tab === key ? 'bg-amber-400 text-zinc-950' : 'text-zinc-300 hover:text-white'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="flex-1" />

        <button
          type="submit"
          disabled={saving}
          className="inline-flex items-center justify-center gap-2 rounded-lg bg-amber-400 px-4 py-2 text-sm font-semibold text-zinc-950 transition-colors hover:bg-amber-300 disabled:opacity-50"
        >
          {saving ? <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <Save className="h-4 w-4" />}
          <span>{saving ? 'Đang lưu...' : 'Lưu cài đặt'}</span>
        </button>
      </div>

      {error && (
        <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {notice && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3.5 text-sm text-emerald-200">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
          <span>{notice}</span>
        </div>
      )}

      {tab === 'ai' && <ComponentsSection />}

      {tab === 'basic' && (
      <section className="space-y-4 rounded-xl border border-white/[0.08] bg-panel p-5">
        <div className="flex items-center gap-2">
          <Wifi className="h-4 w-4 text-amber-400" />
          <h2 className="text-sm font-semibold text-zinc-100">Kết nối Douyin</h2>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label htmlFor="douyin-provider" className="mb-1.5 block text-xs font-medium text-zinc-300">
              Phương thức quét kênh
            </label>
            <select
              id="douyin-provider"
              value={settings.douyin_provider}
              onChange={(e) => updateField('douyin_provider', e.target.value)}
              className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
            >
              <option value="cookie">Cookie Scraper (Miễn phí - dùng Cookie trình duyệt)</option>
              <option value="api">Third-party API (TikHub / RapidAPI)</option>
            </select>
          </div>

        </div>

        {settings.douyin_provider === 'cookie' ? (
          <div>
            <label htmlFor="douyin-cookie" className="mb-1.5 block text-xs font-medium text-slate-300">
              Cookie Douyin (dán chuỗi Cookie từ DevTools của douyin.com)
            </label>
            <textarea
              id="douyin-cookie"
              rows={3}
              value={settings.douyin_cookie}
              onChange={(e) => updateField('douyin_cookie', e.target.value)}
              placeholder="ttwid=...; s_v_web_id=...; passport_csrf_token=..."
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-200 placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <label htmlFor="douyin-api-url" className="mb-1.5 block text-xs font-medium text-slate-300">
                API Base URL
              </label>
              <input
                id="douyin-api-url"
                type="url"
                value={settings.douyin_api_base_url}
                onChange={(e) => updateField('douyin_api_base_url', e.target.value)}
                placeholder="https://api.tikhub.io"
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="douyin-api-key" className="mb-1.5 block text-xs font-medium text-slate-300">
                API Key
              </label>
              <input
                id="douyin-api-key"
                type="password"
                value={settings.douyin_api_key}
                onChange={(e) => updateField('douyin_api_key', e.target.value)}
                placeholder="Nhập API key..."
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={handleTestConnection}
            disabled={testingCookie}
            className="inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-semibold text-slate-100 transition hover:bg-slate-700 disabled:opacity-50"
          >
            {testingCookie ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
            )}
            <span>Kiểm tra kết nối</span>
          </button>

          {cookieStatus && (
            <span
              className={`text-xs font-medium ${
                cookieStatus.ok ? 'text-emerald-300' : 'text-amber-300'
              }`}
            >
              {cookieStatus.text}
            </span>
          )}
        </div>
      </section>
      )}

      {tab === 'ai' && (
      <section className="space-y-4 rounded-xl border border-white/[0.08] bg-panel p-5">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-100"><Cpu size={16} className="text-amber-400" /> Nhận dạng &amp; dịch</h2>
        <div className="grid gap-4 md:grid-cols-2">
          <label className="block text-sm">
            <span className="mb-1.5 block text-xs font-medium text-zinc-300">Nhận dạng giọng Trung (ASR)</span>
            <select
              className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
              value={settings.whisper_model}
              onChange={(e) => updateField('whisper_model', e.target.value)}
            >
              <option value="paraformer-zh">Paraformer-zh ONNX (Chuẩn tiếng Trung nhất, nhanh, nhẹ)</option>
              <option value="paraformer-funasr">Paraformer-zh FunASR (cùng mô hình, PyTorch, nặng ~2 GB)</option>
              <option value="sensevoice-onnx">SenseVoice ONNX (nhẹ, kém chính xác hơn Paraformer)</option>
              <option value="large-v3">Whisper large-v3</option>
              <option value="large-v3-turbo">Whisper large-v3-turbo</option>
              <option value="medium">Whisper medium</option>
              <option value="small">Whisper small</option>
              <option value="base">Whisper base</option>
            </select>
          </label>

          <label className="block text-sm">
            <span className="mb-1.5 block text-xs font-medium text-zinc-300">Bộ dịch Trung – Thái</span>
            <select
              className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
              value={settings.translation_provider || 'local'}
              onChange={(e) => updateField('translation_provider', e.target.value)}
            >
              <option value="local">Hy-MT3 1.8B · MLX (chạy trên Mac, miễn phí)</option>
              <option value="ollama">Ollama GGUF · Qwen2.5 / Hunyuan-MT (Offline Windows &amp; Mac)</option>
              <option value="gemini">Google Gemini (dịch ngữ cảnh tự nhiên — khuyên dùng)</option>
              <option value="openai">OpenAI GPT-4o-mini (trả phí)</option>
              <option value="google_free">Google Translate (miễn phí, dịch sát chữ; lỗi thì tự chuyển Microsoft, Yandex, MyMemory)</option>
            </select>
          </label>
        </div>

        {settings.translation_provider === 'ollama' && (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <label htmlFor="ollama-model" className="mb-1.5 block text-xs font-medium text-zinc-300">
                Tên model Ollama (VD: qwen2.5:7b, hunyuan-mt, qwen3:8b)
              </label>
              <input
                id="ollama-model"
                type="text"
                value={settings.ollama_model}
                onChange={(e) => updateField('ollama_model', e.target.value.trim())}
                placeholder="qwen2.5:7b"
                className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
              />
            </div>

            <div>
              <label htmlFor="ollama-url" className="mb-1.5 block text-xs font-medium text-zinc-300">
                Địa chỉ Ollama cục bộ
              </label>
              <input
                id="ollama-url"
                type="url"
                value={settings.ollama_base_url}
                onChange={(e) => updateField('ollama_base_url', e.target.value.trim())}
                placeholder="http://127.0.0.1:11434"
                className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
              />
            </div>
          </div>
        )}

        {settings.translation_provider === 'gemini' && (
          <div>
            <label htmlFor="gemini-api-key" className="mb-1.5 block text-xs font-medium text-slate-300">
              Gemini API Key (lấy miễn phí tại aistudio.google.com/apikey)
            </label>
            <input
              id="gemini-api-key"
              type="password"
              value={settings.gemini_api_key}
              onChange={(e) => updateField('gemini_api_key', e.target.value.trim())}
              placeholder="AIza..."
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>
        )}

        {settings.translation_provider === 'openai' && (
          <div>
            <label htmlFor="openai-api-key" className="mb-1.5 block text-xs font-medium text-slate-300">
              OpenAI API Key
            </label>
            <input
              id="openai-api-key"
              type="password"
              value={settings.openai_api_key}
              onChange={(e) => updateField('openai_api_key', e.target.value.trim())}
              placeholder="sk-..."
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>
        )}

        <details>
          <summary className="cursor-pointer text-sm">DTK v5 cho series · tùy chọn</summary>
          <p className="mt-3 text-xs text-slate-400">Để trống địa chỉ để quét bằng trình duyệt Douyin trên máy.</p>
          <div className="mt-3 grid gap-3 md:grid-cols-2">
            <label className="text-sm">Địa chỉ DTK trên Mac
              <input className="mt-1 block w-full rounded-lg bg-slate-950 p-2" type="url"
                value={settings.dtk_url} placeholder="http://127.0.0.1:8810"
                onChange={e => updateField('dtk_url', e.target.value.trim())} />
            </label>
            <label className="text-sm">Khóa DTK cục bộ
              <input className="mt-1 block w-full rounded-lg bg-slate-950 p-2" type="password"
                value={settings.dtk_key} onChange={e => updateField('dtk_key', e.target.value.trim())} />
            </label>
          </div>
        </details>
      </section>
      )}

      {tab === 'ai' && <VisionJudgeSection settings={settings} updateField={updateField} />}

      {tab === 'auto' && (
      <section className="space-y-4 rounded-xl border border-white/[0.08] bg-panel p-5">
        <div className="flex items-center gap-2">
          <Sliders className="h-4 w-4 text-amber-400" />
          <h2 className="text-sm font-semibold text-zinc-100">Tự động &amp; xuất video</h2>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label htmlFor="auto-scan" className="mb-1.5 block text-xs font-medium text-zinc-300">
              Tự động quét kênh định kỳ
            </label>
            <select
              id="auto-scan"
              value={String(settings.auto_scan_interval_hours)}
              onChange={(e) => updateField('auto_scan_interval_hours', Number(e.target.value))}
              className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
            >
              <option value="0">Tắt (chỉ quét thủ công)</option>
              <option value="1">Mỗi 1 giờ</option>
              <option value="3">Mỗi 3 giờ</option>
              <option value="6">Mỗi 6 giờ</option>
              <option value="12">Mỗi 12 giờ</option>
              <option value="24">Mỗi 24 giờ</option>
            </select>
          </div>

          <div className="md:col-span-2">
            <label className="flex items-center gap-2.5 text-xs font-medium text-slate-200">
              <input
                type="checkbox"
                checked={settings.auto_edit}
                onChange={(e) => updateField('auto_edit', e.target.checked)}
                className="h-4 w-4 rounded border-slate-600 bg-slate-800 text-indigo-500 focus:ring-indigo-500"
              />
              <span>Tự động chuẩn bị &amp; xuất mọi video mới trong Kho Video</span>
            </label>
            <p className="mt-1.5 text-xs text-slate-400">
              Video nhiều lượt thích làm trước. Tự tắt nếu 3 video liền lỗi (thường do Cookie hết hạn hoặc đầy ổ đĩa).
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
          <div>
            <label htmlFor="default-resolution" className="mb-1.5 block text-xs font-medium text-zinc-300">
              Độ phân giải xuất mặc định
            </label>
            <select
              id="default-resolution"
              value={settings.output_resolution || '1080p'}
              onChange={(e) => updateField('output_resolution', e.target.value)}
              className="w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-xs text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
            >
              <option value="1080p">FHD 1080p (Khuyên dùng)</option>
              <option value="2160p">4K 2160p (Siêu nét cho YouTube)</option>
              <option value="original">Giữ nguyên gốc từ Douyin</option>
            </select>
          </div>

          <div className="space-y-3">
            <label className="flex items-center gap-2.5 text-xs font-medium text-slate-200">
              <input
                type="checkbox"
                checked={settings.default_blur_box.enabled}
                onChange={(e) => updateField('default_blur_box', { enabled: e.target.checked })}
                className="h-4 w-4 rounded border-slate-600 bg-slate-800 text-indigo-500 focus:ring-indigo-500"
              />
              <span>Tự động làm mờ phụ đề Trung gốc cho video mới</span>
            </label>

            <p className="text-xs text-slate-400">App tự dò phụ đề Trung gốc và làm mờ theo từng câu.</p>
          </div>
        </div>
      </section>
      )}

      {tab === 'basic' && (
        <>
          <OutputFolderSection />
          <SubtitleSection settings={settings} updateField={updateField} />
          <VersionSection />
          <LegacySection />
        </>
      )}
    </form>
  )
}

function SubtitleSection({
  settings,
  updateField,
}: {
  settings: AppSettings
  updateField: <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => void
}) {
  const scale = settings.subtitle_scale ?? 1
  const mode = settings.subtitle_color || 'auto'
  const isPreset = PRESET_COLORS.some((c) => c.value === mode)
  const shown = mode === 'auto' ? AUTO_EXAMPLE : mode
  const px1080 = Math.round(1080 * 0.056 * scale)
  const glass = settings.subtitle_glass ?? 0
  const glassBlur = settings.subtitle_glass_blur ?? 28
  // The preview frame is about 13rem wide against 1080 px of video: blur scales with it.
  const card: CSSProperties | undefined = glass > 0
    ? {
        display: 'inline-block',
        padding: '0.28em 0.45em',
        borderRadius: '0.35em',
        background: `rgba(15,13,13,${glass / 100})`,
        border: '1px solid rgba(255,255,255,0.14)',
        backdropFilter: `blur(${(glassBlur * 208) / 1080}px)`,
        WebkitBackdropFilter: `blur(${(glassBlur * 208) / 1080}px)`,
      }
    : undefined

  return (
    <section className="space-y-4 rounded-xl border border-white/[0.08] bg-panel p-5">
      <div className="flex items-center gap-2">
        <Type className="h-4 w-4 text-amber-400" />
        <h2 className="text-sm font-semibold text-zinc-100">Phụ đề</h2>
      </div>

      <div className="grid gap-6 sm:grid-cols-[minmax(0,13rem)_1fr]">
        {/* A 9:16 frame at the export's proportions: the size in cqmin matches the exported pixels. */}
        <div
          aria-label="Xem trước phụ đề"
          role="img"
          className="relative mx-auto aspect-[9/16] w-full max-w-[13rem] overflow-hidden rounded-xl ring-1 ring-white/10"
          style={{
            containerType: 'size',
            // A kitchen wall above a wok: light behind the top caption, dark behind the subtitle.
            background:
              'radial-gradient(42% 22% at 50% 64%, #d98a3a 0%, #8a4a1c 55%, transparent 100%),' +
              'radial-gradient(70% 34% at 50% 64%, #1d1916 0%, #1d1916 70%, transparent 71%),' +
              'linear-gradient(#ddd5c9 0%, #cfc6b8 36%, #3a342e 36%, #24201c 100%)',
          }}
        >
          <p lang="th" className="absolute inset-x-[6%] top-[22.6%] -translate-y-1/2" style={subtitleTextStyle(shown, scale)}>
            ผัดจนกระเทียมหอม
          </p>
          <p lang="th" className="absolute inset-x-[6%] bottom-[30%]" style={subtitleTextStyle(shown, scale)}>
            <span style={card}>
              {/* The export breaks at the space between clauses. */}
              วันนี้มาทำปลาผัดกระเทียมกัน
              <br />
              เนื้อปลานุ่มละลายในปาก
            </span>
          </p>
        </div>

        <div className="space-y-6">
          <div>
            <div className="mb-2 flex items-baseline justify-between gap-3">
              <label htmlFor="subtitle-scale" className="text-xs font-medium text-zinc-300">
                Cỡ chữ
              </label>
              <span className="flex items-baseline gap-3 text-xs tabular-nums text-zinc-400">
                {Math.round(scale * 100)}% ({px1080} px trên video 1080p)
                {scale !== 1 && (
                  <button
                    type="button"
                    onClick={() => updateField('subtitle_scale', 1)}
                    className="rounded text-amber-300 hover:text-amber-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-400"
                  >
                    Về cỡ chuẩn
                  </button>
                )}
              </span>
            </div>
            <input
              id="subtitle-scale"
              type="range"
              min={0.6}
              max={1.8}
              step={0.05}
              value={scale}
              onChange={(e) => updateField('subtitle_scale', Number(e.target.value))}
              className="w-full accent-amber-400"
            />
            <div aria-hidden="true" className="mt-1 flex justify-between text-[11px] text-zinc-500">
              <span>Nhỏ</span>
              <span>Rất lớn</span>
            </div>
          </div>

          <fieldset>
            <legend className="mb-2 text-xs font-medium text-zinc-300">Màu chữ</legend>
            <div role="radiogroup" aria-label="Màu chữ" className="flex flex-wrap gap-2">
              <ColorChoice
                checked={mode === 'auto'}
                onSelect={() => updateField('subtitle_color', 'auto')}
                swatch={`conic-gradient(${AUTO_EXAMPLE} 0 25%, #ffffff 0 50%, #ff4d4d 0 75%, #45c6ff 0)`}
                label="Theo phụ đề gốc"
              />
              {PRESET_COLORS.map((c) => (
                <ColorChoice
                  key={c.value}
                  checked={mode === c.value}
                  onSelect={() => updateField('subtitle_color', c.value)}
                  swatch={c.value}
                  label={c.label}
                />
              ))}
              <label
                className={`relative inline-flex cursor-pointer items-center gap-2 rounded-full border px-3 py-1.5 text-xs transition-colors focus-within:outline focus-within:outline-2 focus-within:outline-amber-400 ${
                  mode !== 'auto' && !isPreset
                    ? 'border-amber-400/70 bg-amber-400/10 text-zinc-50'
                    : 'border-white/10 text-zinc-300 hover:border-white/25'
                }`}
              >
                <input
                  type="color"
                  value={mode !== 'auto' && !isPreset ? mode : '#FF6A3D'}
                  onChange={(e) => updateField('subtitle_color', e.target.value.toUpperCase())}
                  className="h-4 w-4 cursor-pointer rounded-full border-0 bg-transparent p-0"
                />
                Tự chọn
              </label>
            </div>
            <p className="mt-2 text-xs leading-relaxed text-zinc-400">
              {mode === 'auto'
                ? 'Mỗi video lấy màu phụ đề Trung của chính nó; không có thì dùng chữ trắng.'
                : 'Mọi video dùng màu này.'}
            </p>
          </fieldset>

          <div>
            <div className="mb-2 flex items-baseline justify-between gap-3">
              <label htmlFor="subtitle-glass" className="text-xs font-medium text-zinc-300">
                Nền kính mờ
              </label>
              <span className="text-xs tabular-nums text-zinc-400">{glass > 0 ? `Độ đậm ${glass}%` : 'Tắt'}</span>
            </div>
            <input
              id="subtitle-glass"
              type="range"
              min={0}
              max={95}
              step={1}
              value={glass}
              onChange={(e) => {
                const v = Number(e.target.value)
                // Below 10% the card cannot be seen: the slider's start turns it off.
                updateField('subtitle_glass', v > 0 && v < 10 ? 10 : v)
              }}
              className="w-full accent-amber-400"
            />
            <div aria-hidden="true" className="mt-1 flex justify-between text-[11px] text-zinc-500">
              <span>Tắt</span>
              <span>95%</span>
            </div>
            <div className="mb-2 mt-4 flex items-baseline justify-between gap-3">
              <label htmlFor="subtitle-glass-blur" className={`text-xs font-medium ${glass > 0 ? 'text-zinc-300' : 'text-zinc-500'}`}>
                Làm mờ hình phía sau
              </label>
              <span className="text-xs tabular-nums text-zinc-400">{glassBlur} px</span>
            </div>
            <input
              id="subtitle-glass-blur"
              type="range"
              min={0}
              max={80}
              step={1}
              value={glassBlur}
              disabled={glass === 0}
              onChange={(e) => updateField('subtitle_glass_blur', Number(e.target.value))}
              className="w-full accent-amber-400 disabled:opacity-40"
            />
            <p className="mt-2 text-xs leading-relaxed text-zinc-400">
              Một thẻ tối, trong suốt sau phụ đề giúp chữ dễ đọc trên nền rối. Video dọc đã có dải nền phía trên
              thì chỉ có thẻ tối, không làm mờ thêm.
            </p>
          </div>
        </div>
      </div>
    </section>
  )
}

function ColorChoice({
  checked,
  onSelect,
  swatch,
  label,
}: {
  checked: boolean
  onSelect: () => void
  swatch: string
  label: string
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={checked}
      onClick={onSelect}
      className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-400 ${
        checked ? 'border-amber-400/70 bg-amber-400/10 text-zinc-50' : 'border-white/10 text-zinc-300 hover:border-white/25'
      }`}
    >
      <span aria-hidden="true" className="h-4 w-4 rounded-full ring-1 ring-black/40" style={{ background: swatch }} />
      {label}
    </button>
  )
}


function VisionJudgeSection({
  settings,
  updateField,
}: {
  settings: AppSettings
  updateField: <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => void
}) {
  const [check, setCheck] = useState<VisionJudgeCheck | null>(null)
  const [checking, setChecking] = useState(false)

  async function runCheck() {
    setChecking(true)
    try {
      setCheck(await api.checkVisionJudge(settings.vision_model, settings.ollama_base_url))
    } catch (err) {
      setCheck({ ok: false, message: err instanceof Error ? err.message : 'Không kiểm tra được.', pull_command: '' })
    } finally {
      setChecking(false)
    }
  }

  return (
    <section className="space-y-4 rounded-xl border border-white/[0.08] bg-panel p-5">
      <div>
        <h2 className="text-sm font-semibold text-zinc-100">AI nhìn hình (chạy trên máy)</h2>
        <p className="mt-1 text-xs text-zinc-400">
          Mô hình nhìn khung hình qua Ollama để phán đoán từng vùng chữ: phụ đề, tiêu đề, nhãn hay watermark, có cần
          làm mờ, có cần dịch, và đặt chữ Thái ở đâu cho không che tay hay món ăn. Tắt hoặc chưa cài thì app chạy
          như bình thường.
        </p>
      </div>
      <label className="flex items-center gap-2 text-sm text-zinc-200">
        <input
          type="checkbox"
          checked={settings.vision_judge}
          onChange={(e) => updateField('vision_judge', e.target.checked)}
        />
        Dùng AI nhìn hình để phán đoán vùng chữ
      </label>
      <div className="flex flex-wrap items-end gap-3">
        <label className="min-w-56 flex-1 text-xs font-medium text-zinc-300">
          Mô hình nhìn hình
          <input
            type="text"
            value={settings.vision_model}
            onChange={(e) => updateField('vision_model', e.target.value.trim())}
            placeholder="qwen2.5vl:7b"
            className="mt-1.5 block w-full rounded-lg border border-white/[0.1] bg-canvas px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
          />
        </label>
        <button
          type="button"
          onClick={runCheck}
          disabled={checking}
          className="rounded-lg border border-white/[0.12] bg-white/[0.04] px-3 py-2 text-sm font-medium text-zinc-100 hover:bg-white/[0.08] disabled:opacity-50"
        >
          {checking ? 'Đang kiểm tra…' : 'Kiểm tra'}
        </button>
      </div>
      {check && (
        <div role="status" className={`rounded-lg p-3 text-sm ${check.ok ? 'bg-emerald-950 text-emerald-200' : 'bg-amber-950 text-amber-100'}`}>
          <p>{check.message}</p>
          {!check.ok && check.pull_command && (
            <div className="mt-2 flex items-center gap-2">
              <code className="rounded bg-black/40 px-2 py-1 font-mono text-xs">{check.pull_command}</code>
              <button
                type="button"
                className="text-xs underline"
                onClick={() => navigator.clipboard?.writeText(check.pull_command)}
              >
                Chép lệnh
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}

function VersionSection() {
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  const [checking, setChecking] = useState(false)
  const [checked, setChecked] = useState(false)

  useEffect(() => {
    api.getUpdate().then(setStatus).catch(() => undefined)
    // The bar at the top polls while a download runs; follow it so the progress shows here too.
    const onStatus = (e: Event) => setStatus((e as CustomEvent<UpdateStatus>).detail)
    window.addEventListener(UPDATE_EVENT, onStatus)
    return () => window.removeEventListener(UPDATE_EVENT, onStatus)
  }, [])

  async function runCheck() {
    setChecking(true)
    try {
      const fresh = await api.getUpdate(true)
      setStatus(fresh)
      window.dispatchEvent(new CustomEvent(UPDATE_EVENT, { detail: fresh }))
    } catch (err) {
      setStatus((prev) =>
        prev ? { ...prev, newer: false, message: err instanceof Error ? err.message : 'Không kiểm tra được.' } : prev,
      )
    } finally {
      setChecking(false)
      setChecked(true)
    }
  }

  const [restarting, setRestarting] = useState(false)
  const [restartError, setRestartError] = useState('')

  async function restart() {
    setRestarting(true)
    setRestartError('')
    try {
      const fresh = await api.startUpdate()
      setStatus(fresh)
      window.dispatchEvent(new CustomEvent(UPDATE_EVENT, { detail: fresh }))
    } catch (err) {
      setRestartError(err instanceof Error ? err.message : 'Không bắt đầu cập nhật được.')
      setRestarting(false)
    }
  }

  let result = ''
  if ((checked || status?.state === 'ready' || status?.state === 'downloading') && status) {
    if (status.newer) result = status.state === 'ready' ? `Bản ${status.latest} đã tải xong` : status.state === 'downloading' ? `Đang tải bản ${status.latest}… ${Math.round(status.progress * 100)}%` : `Có bản mới ${status.latest}`
    else if (status.message) result = status.message
    else result = 'Đã là bản mới nhất'
  }

  return (
    <section className="space-y-3 rounded-xl border border-white/[0.08] bg-panel p-5">
      <h2 className="text-sm font-semibold text-zinc-100">Phiên bản</h2>
      <div className="flex flex-wrap items-center gap-3">
        <p className="text-sm text-zinc-300">Đang dùng {status?.current ?? '…'}</p>
        <button
          type="button"
          onClick={runCheck}
          disabled={checking}
          className="rounded-lg border border-white/[0.12] bg-white/[0.04] px-3 py-2 text-sm font-medium text-zinc-100 hover:bg-white/[0.08] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 disabled:opacity-50"
        >
          {checking ? 'Đang kiểm tra…' : 'Kiểm tra cập nhật'}
        </button>
        {result && (
          <p role="status" className="text-sm text-zinc-300">
            {result}
          </p>
        )}
        {status?.newer && status.can_install && (status.state === 'ready' || status.state === 'error') && (
          <button
            type="button"
            onClick={restart}
            disabled={restarting}
            className="rounded-lg bg-amber-400 px-3 py-2 text-sm font-semibold text-zinc-950 hover:bg-amber-300 disabled:opacity-60"
          >
            {restarting ? 'Đang khởi động lại…' : status.state === 'error' ? 'Thử lại cập nhật' : 'Khởi động lại để cập nhật'}
          </button>
        )}
        {restartError && <p className="text-sm text-rose-300">{restartError}</p>}
      </div>
      {status?.state === 'downloading' && <DownloadBar progress={status.progress} />}
    </section>
  )
}

function formatGb(bytes: number): string {
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`
}

type FolderPicker = { choose_folder?: (start: string) => Promise<string | null> }

function folderPicker(): FolderPicker | undefined {
  return (window as unknown as { pywebview?: { api?: FolderPicker } }).pywebview?.api
}

function OutputFolderSection() {
  const [folder, setFolder] = useState<OutputFolder | null>(null)
  const [typed, setTyped] = useState('')
  const [message, setMessage] = useState('')

  useEffect(() => {
    api.getOutputFolder().then((f) => { setFolder(f); setTyped(f.path) }).catch(() => undefined)
  }, [])

  async function save(outputDir: string) {
    setMessage('')
    try {
      await api.updateSettings({ output_dir: outputDir })
      const f = await api.getOutputFolder()
      setFolder(f)
      setTyped(f.path)
      setMessage('Đã lưu. Video xuất từ giờ sẽ nằm ở thư mục này.')
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Không lưu được thư mục.')
    }
  }

  async function choose() {
    const picked = await folderPicker()?.choose_folder?.(folder?.path ?? '')
    if (picked) await save(picked)
  }

  const canPick = Boolean(folderPicker()?.choose_folder)
  return (
    <section className="space-y-3 rounded-xl border border-white/[0.08] bg-panel p-5">
      <h2 className="text-sm font-semibold text-zinc-100">Thư mục lưu video xuất</h2>
      {canPick ? (
        <p className="break-all text-sm text-zinc-300">{folder?.path ?? '…'}</p>
      ) : (
        <input
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          aria-label="Thư mục lưu video xuất"
          className="w-full rounded-lg border border-white/[0.12] bg-black/30 px-3 py-2 text-sm text-zinc-100"
        />
      )}
      <div className="flex flex-wrap items-center gap-3">
        {canPick ? (
          <button
            type="button"
            onClick={choose}
            className="rounded-lg bg-amber-400 px-3 py-2 text-sm font-semibold text-zinc-950 hover:bg-amber-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-200"
          >
            Chọn thư mục…
          </button>
        ) : (
          <button
            type="button"
            onClick={() => save(typed.trim())}
            className="rounded-lg bg-amber-400 px-3 py-2 text-sm font-semibold text-zinc-950 hover:bg-amber-300"
          >
            Lưu thư mục
          </button>
        )}
        {folder?.custom && (
          <button
            type="button"
            onClick={() => save('')}
            className="rounded-lg border border-white/[0.12] bg-white/[0.04] px-3 py-2 text-sm font-medium text-zinc-100 hover:bg-white/[0.08]"
          >
            Dùng thư mục mặc định
          </button>
        )}
      </div>
      {message && <p role="status" className="text-sm text-zinc-300">{message}</p>}
    </section>
  )
}

function LegacySection() {
  const [locations, setLocations] = useState<LegacyLocation[]>([])
  const [error, setError] = useState('')
  const [removing, setRemoving] = useState('')

  async function load() {
    try {
      setLocations(await api.listLegacy())
    } catch {
      setLocations([])
    }
  }

  useEffect(() => {
    void load()
  }, [])

  if (locations.length === 0) return null

  async function remove(location: LegacyLocation) {
    if (!(await askConfirm(`Xoá ${location.label}? Không hoàn tác được.`, 'Xoá'))) return
    setError('')
    setRemoving(location.key)
    try {
      await api.removeLegacy(location.key)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không xoá được.')
    } finally {
      setRemoving('')
      await load()
    }
  }

  async function removeAll() {
    const list = locations.map((l) => `• ${l.label} (${formatGb(l.size_bytes)})`).join('\n')
    if (!(await askConfirm(`Xoá tất cả thư mục cũ dưới đây? Không hoàn tác được.\n\n${list}`, 'Xoá tất cả'))) return
    setError('')
    setRemoving('all')
    const failed: string[] = []
    for (const location of locations) {
      try {
        await api.removeLegacy(location.key)
      } catch {
        failed.push(location.label)
      }
    }
    if (failed.length) setError(`Không xoá được: ${failed.join(', ')}. Hãy đóng các app đang dùng chúng rồi thử lại.`)
    setRemoving('')
    await load()
  }

  const total = locations.reduce((sum, l) => sum + l.size_bytes, 0)

  return (
    <section id="old-folders" className="space-y-3 rounded-xl border border-white/[0.08] bg-panel p-5">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold text-zinc-100">Thư mục cũ</h2>
        <p className="mt-1 text-xs text-zinc-400">
            Bản trước để video, thư viện và mô hình rải rác trên ổ đĩa. Bản này không dùng chúng nữa; xoá để lấy lại
            chỗ trống. Ollama và mô hình của nó không nằm trong danh sách này.
          </p>
        </div>
        <button
          type="button"
          onClick={removeAll}
          disabled={removing !== ''}
          className="rounded-lg bg-red-500/90 px-3 py-2 text-sm font-semibold text-white hover:bg-red-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-300 disabled:opacity-50"
        >
          {removing === 'all' ? 'Đang xoá…' : `Xoá tất cả (${formatGb(total)})`}
        </button>
      </div>
      <ul className="divide-y divide-white/[0.06]">
        {locations.map((location) => (
          <li key={location.key} className="flex flex-wrap items-center gap-3 py-2.5">
            <div className="min-w-0 flex-1">
              <p className="text-sm text-zinc-100">{location.label}</p>
              <p className="truncate text-xs text-zinc-500" title={location.path}>
                {location.path}
              </p>
            </div>
            <span className="text-sm tabular-nums text-zinc-300">{formatGb(location.size_bytes)}</span>
            <button
              type="button"
              onClick={() => remove(location)}
              disabled={removing !== ''}
              className="rounded-lg border border-red-400/40 px-3 py-1.5 text-sm font-medium text-red-200 hover:bg-red-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400 disabled:opacity-50"
            >
              {removing === location.key ? 'Đang xoá…' : 'Xoá'}
            </button>
          </li>
        ))}
      </ul>
      {error && (
        <p role="alert" className="text-sm text-red-300">
          {error}
        </p>
      )}
    </section>
  )
}
