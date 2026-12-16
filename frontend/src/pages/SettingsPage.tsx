import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Save,
  ShieldCheck,
  Sliders,
  Sparkles,
  Wifi,
} from 'lucide-react'
import { api } from '../api'
import type { AppSettings } from '../api'

export function SettingsPage() {
  const [settings, setSettings] = useState<AppSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [testingCookie, setTestingCookie] = useState(false)

  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [cookieStatus, setCookieStatus] = useState<{ ok: boolean; text: string } | null>(null)
  const [showKeys, setShowKeys] = useState(false)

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

  function updateDefaultBlur(patch: Partial<AppSettings['default_blur_box']>) {
    setSettings((prev) => {
      if (!prev) return prev
      const minSize = 0.04
      const round4 = (v: number) => Math.round(v * 10000) / 10000
      const next = { ...prev.default_blur_box, ...patch }
      if (patch.x_pct !== undefined) {
        next.x_pct = round4(Math.min(1 - minSize, Math.max(0, patch.x_pct)))
        next.w_pct = round4(Math.max(minSize, Math.min(next.w_pct, 1 - next.x_pct)))
      } else if (patch.w_pct !== undefined) {
        next.w_pct = round4(Math.min(1, Math.max(minSize, patch.w_pct)))
        next.x_pct = round4(Math.max(0, Math.min(next.x_pct, 1 - next.w_pct)))
      }
      if (patch.y_pct !== undefined) {
        next.y_pct = round4(Math.min(1 - minSize, Math.max(0, patch.y_pct)))
        next.h_pct = round4(Math.max(minSize, Math.min(next.h_pct, 1 - next.y_pct)))
      } else if (patch.h_pct !== undefined) {
        next.h_pct = round4(Math.min(1, Math.max(minSize, patch.h_pct)))
        next.y_pct = round4(Math.max(0, Math.min(next.y_pct, 1 - next.h_pct)))
      }
      return { ...prev, default_blur_box: next }
    })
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
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Cài đặt hệ thống</h1>
          <p className="mt-1 text-sm text-slate-400">
            Chạy 100% miễn phí mặc định, hoặc bật API trả phí bất cứ lúc nào. Mọi khóa chỉ lưu cục bộ trong <code className="rounded bg-slate-800 px-1.5 py-0.5 text-xs text-slate-200">data/app.db</code>.
          </p>
        </div>

        <button
          type="submit"
          disabled={saving}
          className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-indigo-500 disabled:opacity-50"
        >
          {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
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

      {/* 1. Douyin Source */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-4">
        <div className="flex items-center gap-2">
          <Wifi className="h-4 w-4 text-indigo-400" />
          <h2 className="text-base font-semibold text-white">1. Nguồn dữ liệu Douyin</h2>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label htmlFor="douyin-provider" className="mb-1.5 block text-xs font-medium text-slate-300">
              Phương thức quét kênh
            </label>
            <select
              id="douyin-provider"
              value={settings.douyin_provider}
              onChange={(e) => updateField('douyin_provider', e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
            >
              <option value="cookie">Cookie Scraper (Miễn phí - dùng Cookie trình duyệt)</option>
              <option value="api">Third-party API (TikHub / RapidAPI)</option>
            </select>
          </div>

          <div>
            <label htmlFor="auto-scan" className="mb-1.5 block text-xs font-medium text-slate-300">
              Tự động quét kênh định kỳ
            </label>
            <select
              id="auto-scan"
              value={String(settings.auto_scan_interval_hours)}
              onChange={(e) => updateField('auto_scan_interval_hours', Number(e.target.value))}
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
            >
              <option value="0">Tắt (chỉ quét thủ công)</option>
              <option value="1">Mỗi 1 giờ</option>
              <option value="3">Mỗi 3 giờ</option>
              <option value="6">Mỗi 6 giờ</option>
              <option value="12">Mỗi 12 giờ</option>
              <option value="24">Mỗi 24 giờ</option>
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
                type={showKeys ? 'text' : 'password'}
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

      {/* 2. AI Pipeline Providers */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-5">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-indigo-400" />
          <h2 className="text-base font-semibold text-white">2. Bộ xử lý AI (Miễn phí / Trả phí)</h2>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {/* ASR */}
          <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
            <label htmlFor="asr-provider" className="block text-xs font-semibold text-slate-200">
              Nhận diện giọng Trung (ASR)
            </label>
            <select
              id="asr-provider"
              value={settings.asr_provider}
              onChange={(e) => updateField('asr_provider', e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
            >
              <option value="faster_whisper">Faster-Whisper (Miễn phí - Cục bộ)</option>
              <option value="openai">OpenAI Whisper API (Trả phí)</option>
            </select>

            {settings.asr_provider === 'faster_whisper' && (
              <div>
                <label htmlFor="whisper-model" className="mb-1 block text-[11px] text-slate-400">
                  Kích thước model Whisper
                </label>
                <select
                  id="whisper-model"
                  value={settings.whisper_model}
                  onChange={(e) => updateField('whisper_model', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
                >
                  <option value="tiny">tiny (Nhanh nhất)</option>
                  <option value="base">base</option>
                  <option value="small">small (Cân bằng)</option>
                  <option value="medium">medium (Khuyên dùng)</option>
                  <option value="large-v3">large-v3 (Chính xác nhất)</option>
                </select>
              </div>
            )}
          </div>

          {/* Translation */}
          <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
            <label htmlFor="trans-provider" className="block text-xs font-semibold text-slate-200">
              Dịch Trung → Thái
            </label>
            <select
              id="trans-provider"
              value={settings.translation_provider}
              onChange={(e) => updateField('translation_provider', e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
            >
              <option value="google_free">Google Translate (Miễn phí)</option>
              <option value="gemini">Gemini API (Trả phí - Tự nhiên hơn)</option>
              <option value="openai">OpenAI GPT (Trả phí)</option>
            </select>
          </div>

          {/* TTS */}
          <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
            <label htmlFor="tts-provider" className="block text-xs font-semibold text-slate-200">
              Lồng tiếng Thái (TTS)
            </label>
            <select
              id="tts-provider"
              value={settings.tts_provider}
              onChange={(e) => updateField('tts_provider', e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
            >
              <option value="edge_tts">Edge TTS (Miễn phí - Giọng Neural Thái)</option>
              <option value="elevenlabs">ElevenLabs (Trả phí)</option>
              <option value="openai">OpenAI TTS (Trả phí)</option>
            </select>

            <div>
              <label htmlFor="tts-voice" className="mb-1 block text-[11px] text-slate-400">
                Giọng mặc định
              </label>
              {settings.tts_provider === 'edge_tts' ? (
                <select
                  id="tts-voice"
                  value={settings.tts_voice}
                  onChange={(e) => updateField('tts_voice', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
                >
                  <option value="th-TH-PremwadeeNeural">th-TH-PremwadeeNeural (Nữ)</option>
                  <option value="th-TH-NiwatNeural">th-TH-NiwatNeural (Nam)</option>
                </select>
              ) : (
                <input
                  id="tts-voice"
                  type="text"
                  value={settings.tts_voice}
                  onChange={(e) => updateField('tts_voice', e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
                />
              )}
            </div>
          </div>
        </div>

        {/* API Keys */}
        <div className="space-y-3 border-t border-slate-800 pt-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-xs font-semibold text-slate-300">
              <KeyRound className="h-3.5 w-3.5 text-slate-400" />
              <span>API Keys (chỉ cần nhập nếu chọn dịch vụ trả phí)</span>
            </div>
            <button
              type="button"
              onClick={() => setShowKeys((v) => !v)}
              className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-slate-200"
            >
              {showKeys ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              <span>{showKeys ? 'Ẩn khóa' : 'Hiện khóa'}</span>
            </button>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
            <div>
              <label htmlFor="key-openai" className="mb-1 block text-xs text-slate-400">
                OpenAI API Key
              </label>
              <input
                id="key-openai"
                type={showKeys ? 'text' : 'password'}
                value={settings.openai_api_key}
                onChange={(e) => updateField('openai_api_key', e.target.value)}
                placeholder="sk-..."
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-600 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="key-gemini" className="mb-1 block text-xs text-slate-400">
                Gemini API Key
              </label>
              <input
                id="key-gemini"
                type={showKeys ? 'text' : 'password'}
                value={settings.gemini_api_key}
                onChange={(e) => updateField('gemini_api_key', e.target.value)}
                placeholder="AIza..."
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-600 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="key-eleven" className="mb-1 block text-xs text-slate-400">
                ElevenLabs API Key
              </label>
              <input
                id="key-eleven"
                type={showKeys ? 'text' : 'password'}
                value={settings.elevenlabs_api_key}
                onChange={(e) => updateField('elevenlabs_api_key', e.target.value)}
                placeholder="xi-..."
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-600 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="eleven-voice-id" className="mb-1 block text-xs text-slate-400">
                ElevenLabs Voice ID
              </label>
              <input
                id="eleven-voice-id"
                type="text"
                value={settings.elevenlabs_voice_id}
                onChange={(e) => updateField('elevenlabs_voice_id', e.target.value)}
                placeholder="VD: 21m00Tcm4TlvDq8ikWAM"
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-600 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>
        </div>
      </section>

      {/* 3. Audio Ducking & Default Blur Box */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 space-y-4">
        <div className="flex items-center gap-2">
          <Sliders className="h-4 w-4 text-indigo-400" />
          <h2 className="text-base font-semibold text-white">3. Âm thanh &amp; Vùng làm mờ mặc định</h2>
        </div>

        <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
          <div>
            <div className="mb-1.5 flex items-center justify-between text-xs font-medium text-slate-300">
              <label htmlFor="default-ducking">Mức giảm nhạc nền khi có giọng Thái (Ducking)</label>
              <span className="font-semibold text-indigo-300 tabular-nums">
                {settings.ducking_db.toFixed(1)} dB
              </span>
            </div>
            <input
              id="default-ducking"
              type="range"
              min={-20}
              max={-4}
              step={0.5}
              value={settings.ducking_db}
              onChange={(e) => updateField('ducking_db', Number(e.target.value))}
              className="mt-2 h-2 w-full accent-indigo-500"
            />
            <p className="mt-1.5 text-xs text-slate-400">
              Giữ nguyên nhạc nền &amp; hiệu ứng âm thanh ở các đoạn im lặng, chỉ hạ âm lượng khi giọng Thái cất lên.
            </p>

            <div className="mt-4">
              <label htmlFor="default-resolution" className="mb-1.5 block text-xs font-medium text-slate-300">
                Độ phân giải xuất mặc định
              </label>
              <select
                id="default-resolution"
                value={settings.output_resolution || '1080p'}
                onChange={(e) => updateField('output_resolution', e.target.value)}
                className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-indigo-500 focus:outline-none"
              >
                <option value="1080p">FHD 1080p (Khuyên dùng)</option>
                <option value="2160p">4K 2160p (Siêu nét cho YouTube)</option>
                <option value="original">Giữ nguyên gốc từ Douyin</option>
              </select>
            </div>
          </div>

          <div className="space-y-3">
            <label className="flex items-center gap-2.5 text-xs font-medium text-slate-200">
              <input
                type="checkbox"
                checked={settings.default_blur_box.enabled}
                onChange={(e) => updateDefaultBlur({ enabled: e.target.checked })}
                className="h-4 w-4 rounded border-slate-600 bg-slate-800 text-indigo-500 focus:ring-indigo-500"
              />
              <span>Tự động bật khung làm mờ chữ Trung cho video mới</span>
            </label>

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {(
                [
                  ['x_pct', 'X (%)'],
                  ['y_pct', 'Y (%)'],
                  ['w_pct', 'Rộng (%)'],
                  ['h_pct', 'Cao (%)'],
                ] as const
              ).map(([field, label]) => (
                <div key={field}>
                  <label htmlFor={`blur-${field}`} className="mb-1 block text-[11px] text-slate-400">
                    {label}
                  </label>
                  <input
                    id={`blur-${field}`}
                    type="number"
                    min={field === 'w_pct' || field === 'h_pct' ? 4 : 0}
                    max={field === 'x_pct' || field === 'y_pct' ? 96 : 100}
                    step={1}
                    value={Math.round(settings.default_blur_box[field] * 100)}
                    onChange={(e) => {
                      const raw = Number(e.target.value)
                      if (Number.isNaN(raw)) return
                      updateDefaultBlur({ [field]: raw / 100 })
                    }}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white tabular-nums focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>
    </form>
  )
}
