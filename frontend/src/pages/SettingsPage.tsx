import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Loader2,
  Save,
  ShieldCheck,
  Sliders,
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
          <h1 className="text-xl font-semibold tracking-tight text-zinc-50 sm:text-2xl">Cài đặt hệ thống</h1>
          <p className="mt-1 text-sm text-zinc-400">
            Nhận dạng và dịch phụ đề tiếng Thái chạy cục bộ trên máy. Giữ nguyên âm thanh gốc từ Douyin.
          </p>
        </div>

        <button
          type="submit"
          disabled={saving}
          className="inline-flex items-center justify-center gap-2 rounded-lg bg-zinc-50 px-4 py-2 text-sm font-semibold text-zinc-950 transition-colors hover:bg-white disabled:opacity-50"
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

      {/* 1. Douyin Source */}
      <section className="space-y-4 rounded-xl border border-white/[0.08] bg-[#121216] p-5">
        <div className="flex items-center gap-2">
          <Wifi className="h-4 w-4 text-amber-400" />
          <h2 className="text-sm font-semibold text-zinc-100">1. Nguồn dữ liệu Douyin</h2>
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
              className="w-full rounded-lg border border-white/[0.1] bg-[#0A0A0C] px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
            >
              <option value="cookie">Cookie Scraper (Miễn phí - dùng Cookie trình duyệt)</option>
              <option value="api">Third-party API (TikHub / RapidAPI)</option>
            </select>
          </div>

          <div>
            <label htmlFor="auto-scan" className="mb-1.5 block text-xs font-medium text-zinc-300">
              Tự động quét kênh định kỳ
            </label>
            <select
              id="auto-scan"
              value={String(settings.auto_scan_interval_hours)}
              onChange={(e) => updateField('auto_scan_interval_hours', Number(e.target.value))}
              className="w-full rounded-lg border border-white/[0.1] bg-[#0A0A0C] px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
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

      <section className="space-y-4 rounded-xl border border-white/[0.08] bg-[#121216] p-5">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-100"><Cpu size={16} className="text-amber-400" /> 2. Xử lý AI &amp; Dịch thuật</h2>
        <div className="grid gap-4 md:grid-cols-2">
          <label className="block text-sm">
            <span className="mb-1.5 block text-xs font-medium text-zinc-300">Nhận dạng giọng Trung (ASR)</span>
            <select
              className="w-full rounded-lg border border-white/[0.1] bg-[#0A0A0C] px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
              value={settings.whisper_model}
              onChange={(e) => updateField('whisper_model', e.target.value)}
            >
              <option value="paraformer-zh">FunASR Paraformer-zh (Alibaba — Chuẩn tiếng Trung nhất)</option>
              <option value="sensevoice-onnx">SenseVoice ONNX (sherpa-onnx — Siêu nhẹ &amp; nhanh cho Windows)</option>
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
              className="w-full rounded-lg border border-white/[0.1] bg-[#0A0A0C] px-3 py-2 text-sm text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
              value={settings.translation_provider || 'local'}
              onChange={(e) => updateField('translation_provider', e.target.value)}
            >
              <option value="local">Hy-MT3 1.8B · MLX (chạy trên Mac, miễn phí)</option>
              <option value="ollama">Ollama GGUF · Qwen2.5 / Hunyuan-MT (Offline Windows &amp; Mac)</option>
              <option value="gemini">Google Gemini (dịch ngữ cảnh tự nhiên — khuyên dùng)</option>
              <option value="openai">OpenAI GPT-4o-mini (trả phí)</option>
              <option value="google_free">Google Translate (miễn phí, dịch sát chữ)</option>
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
                className="w-full rounded-lg border border-white/[0.1] bg-[#0A0A0C] px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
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
                className="w-full rounded-lg border border-white/[0.1] bg-[#0A0A0C] px-3 py-2 text-sm text-zinc-100 placeholder-zinc-600 focus-visible:border-amber-400 focus-visible:outline-none"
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

      {/* 3. Output Resolution & Default Blur Box */}
      <section className="space-y-4 rounded-xl border border-white/[0.08] bg-[#121216] p-5">
        <div className="flex items-center gap-2">
          <Sliders className="h-4 w-4 text-amber-400" />
          <h2 className="text-sm font-semibold text-zinc-100">3. Xuất video &amp; Vùng làm mờ mặc định</h2>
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
              className="w-full rounded-lg border border-white/[0.1] bg-[#0A0A0C] px-3 py-2 text-xs text-zinc-100 focus-visible:border-amber-400 focus-visible:outline-none"
            >
              <option value="1080p">FHD 1080p (Khuyên dùng)</option>
              <option value="2160p">4K 2160p (Siêu nét cho YouTube)</option>
              <option value="original">Giữ nguyên gốc từ Douyin</option>
            </select>
            <p className="mt-1.5 text-xs text-slate-400">
              Video xuất giữ nguyên âm thanh gốc (stream copy, không lồng tiếng) và gắn phụ đề tiếng Thái HarfBuzz sắc nét.
            </p>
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
