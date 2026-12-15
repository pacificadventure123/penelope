import { useEffect, useState } from 'react'
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  FileUp,
  FolderPlus,
  History,
  LogIn,
  LogOut,
  Mail,
  Save,
  Settings as SettingsIcon,
  Shield,
  Trash2,
} from 'lucide-react'
import { api } from '../api'
import type { AuditEntry, GoogleStatus, InstalledModel, Settings } from '../types'

interface SettingsPanelProps {
  installedModels: InstalledModel[]
  googleNotice?: string | null
  onSaved: (settings: Settings) => void
  onGoogleChanged: () => void
}

export function SettingsPanel({
  installedModels,
  googleNotice,
  onSaved,
  onGoogleChanged,
}: SettingsPanelProps) {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [newFolder, setNewFolder] = useState('')
  const [saving, setSaving] = useState(false)
  const [savedNotice, setSavedNotice] = useState(false)
  const [audit, setAudit] = useState<AuditEntry[]>([])

  // Google Account OAuth state
  const [google, setGoogle] = useState<GoogleStatus | null>(null)
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [googleBusy, setGoogleBusy] = useState(false)
  const [googleError, setGoogleError] = useState<string | null>(null)
  const [driveAuditMsg, setDriveAuditMsg] = useState<string | null>(null)
  const [showSetupGuide, setShowSetupGuide] = useState(false)
  const [copiedUri, setCopiedUri] = useState(false)

  useEffect(() => {
    api.getSettings().then(setSettings).catch(() => {})
    api.getAuditLog(30).then(setAudit).catch(() => {})
    api.getGoogleStatus().then(setGoogle).catch(() => {})
  }, [])

  if (!settings) {
    return <div className="p-6 text-xs text-slate-400">Loading settings...</div>
  }

  const llms = installedModels.filter((m) => m.type === 'llm')
  const embeddings = installedModels.filter((m) => m.type === 'embedding')

  const save = async (next: Settings) => {
    setSaving(true)
    try {
      const updated = await api.updateSettings(next)
      setSettings(updated)
      onSaved(updated)
      setSavedNotice(true)
      setTimeout(() => setSavedNotice(false), 2000)
    } finally {
      setSaving(false)
    }
  }

  const addFolder = () => {
    const f = newFolder.trim()
    if (!f) return
    if (settings.allowed_folders.includes(f)) {
      setNewFolder('')
      return
    }
    const next = { ...settings, allowed_folders: [...settings.allowed_folders, f] }
    setSettings(next)
    setNewFolder('')
    save(next)
  }

  const removeFolder = (folder: string) => {
    const next = {
      ...settings,
      allowed_folders: settings.allowed_folders.filter((x) => x !== folder),
    }
    setSettings(next)
    save(next)
  }

  const handleUploadGoogleJson = async (file: File | undefined) => {
    if (!file) return
    setGoogleBusy(true)
    setGoogleError(null)
    try {
      const st = await api.uploadGoogleCredentials(file)
      setGoogle(st)
      onGoogleChanged()
    } catch (err) {
      setGoogleError(err instanceof Error ? err.message : 'Failed to load credentials JSON')
    } finally {
      setGoogleBusy(false)
    }
  }

  const handleSaveManualGoogle = async () => {
    setGoogleBusy(true)
    setGoogleError(null)
    try {
      const st = await api.saveGoogleManualCredentials(clientId, clientSecret)
      setGoogle(st)
      setClientId('')
      setClientSecret('')
      onGoogleChanged()
    } catch (err) {
      setGoogleError(err instanceof Error ? err.message : 'Failed to save credentials')
    } finally {
      setGoogleBusy(false)
    }
  }

  const handleGoogleSignIn = async () => {
    setGoogleBusy(true)
    setGoogleError(null)
    try {
      const { auth_url } = await api.getGoogleAuthUrl()
      window.location.href = auth_url
    } catch (err) {
      setGoogleError(err instanceof Error ? err.message : 'Could not start Google sign-in')
      setGoogleBusy(false)
    }
  }

  const handleGoogleDisconnect = async () => {
    setGoogleBusy(true)
    setGoogleError(null)
    try {
      const st = await api.disconnectGoogle()
      setGoogle(st)
      onGoogleChanged()
    } finally {
      setGoogleBusy(false)
    }
  }

  const handleGoogleClearCreds = async () => {
    setGoogleBusy(true)
    setGoogleError(null)
    try {
      const st = await api.clearGoogleCredentials()
      setGoogle(st)
      onGoogleChanged()
    } finally {
      setGoogleBusy(false)
    }
  }

  const copyRedirectUri = () => {
    const uri = google?.redirect_uri || 'http://127.0.0.1:8790/api/google/callback'
    navigator.clipboard?.writeText(uri)
    setCopiedUri(true)
    setTimeout(() => setCopiedUri(false), 1800)
  }

  const handleVerifyDriveFolder = async () => {
    setGoogleBusy(true)
    setGoogleError(null)
    setDriveAuditMsg(null)
    try {
      const res = await api.verifyPenelopeDriveFolder()
      setSettings((prev) =>
        prev
          ? {
              ...prev,
              penelope_drive_folder_id: res.folder_id,
              penelope_drive_folder_name: res.folder_name,
            }
          : prev,
      )
      setDriveAuditMsg(
        res.is_private
          ? `Verified private (owner-only, zero shared files) · ${res.file_count} item(s) inside.`
          : `Warning: Found shared permissions or shared files (${res.shared_children.join(', ')}).`,
      )
    } catch (err) {
      setGoogleError(err instanceof Error ? err.message : 'Folder privacy audit failed')
    } finally {
      setGoogleBusy(false)
    }
  }

  return (
    <div className="mx-auto flex h-full w-full max-w-4xl flex-col gap-6 overflow-y-auto p-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="flex items-center gap-2 text-lg font-semibold text-slate-100">
            <SettingsIcon className="h-5 w-5 text-indigo-400" />
            Penelope Settings
          </h1>
          <p className="mt-1 text-xs text-slate-400">
            Configure Google Account sign-in, local model roles, workspace guardrails, and tools.
          </p>
        </div>
        <button
          disabled={saving}
          onClick={() => save(settings)}
          className="flex items-center gap-1.5 rounded-lg bg-indigo-500 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-400 disabled:opacity-50"
        >
          <Save className="h-3.5 w-3.5" />
          {savedNotice ? 'Saved!' : saving ? 'Saving...' : 'Save Changes'}
        </button>
      </div>

      {/* Google Account OAuth (Gmail, Drive, Calendar) */}
      <section className="rounded-xl border border-sky-400/20 bg-[#121624] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-sky-300">
              <Mail className="h-3.5 w-3.5" />
              Google Account (Gmail, Google Drive &amp; Calendar)
            </h2>
            <p className="mt-1 text-[11px] text-slate-400">
              Sign in via local OAuth 2.0. Tokens stay strictly on your PC, your local LM Studio
              models process everything locally, and sending emails/creating events always asks for
              your approval.
            </p>
          </div>
          {google?.signed_in && (
            <span className="flex items-center gap-1.5 rounded-full bg-emerald-500/15 px-2.5 py-1 text-[11px] font-medium text-emerald-300 ring-1 ring-emerald-500/30">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Connected
            </span>
          )}
        </div>

        {googleNotice && (
          <div className="mt-3 rounded-lg border border-sky-400/30 bg-sky-500/10 px-3 py-2 text-xs text-sky-200">
            {googleNotice}
          </div>
        )}
        {googleError && (
          <div className="mt-3 rounded-lg border border-rose-400/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {googleError}
          </div>
        )}

        {google?.signed_in ? (
          <div className="mt-3 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/8 bg-[#0b0e18] p-3">
              <div className="flex items-center gap-3">
                {google.picture ? (
                  <img
                    src={google.picture}
                    alt={google.name || google.email}
                    className="h-9 w-9 rounded-full border border-white/15"
                  />
                ) : (
                  <div className="flex h-9 w-9 items-center justify-center rounded-full bg-sky-500/20 text-sm font-bold text-sky-200">
                    {(google.email || 'G')[0].toUpperCase()}
                  </div>
                )}
                <div>
                  <div className="text-xs font-semibold text-slate-100">
                    {google.name || google.email || 'Google Account'}
                  </div>
                  <div className="text-[11px] text-slate-400">{google.email}</div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  disabled={googleBusy}
                  onClick={handleGoogleDisconnect}
                  className="flex items-center gap-1.5 rounded-lg border border-rose-400/30 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  Sign Out
                </button>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap gap-1.5">
                {google.services.map((svc) => (
                  <span
                    key={svc}
                    className="rounded-full bg-sky-500/12 px-2.5 py-0.5 text-[11px] text-sky-200 ring-1 ring-sky-400/20"
                  >
                    {svc}
                  </span>
                ))}
              </div>
              <label className="flex cursor-pointer items-center gap-2 text-slate-300">
                <span>Allow Penelope to use Google tools</span>
                <input
                  type="checkbox"
                  checked={settings.google_tools_enabled ?? true}
                  onChange={(e) => {
                    const next = { ...settings, google_tools_enabled: e.target.checked }
                    setSettings(next)
                    save(next)
                  }}
                  className="accent-sky-500"
                />
              </label>
            </div>
          </div>
        ) : google?.configured ? (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/8 bg-[#0b0e18] p-3">
            <div className="text-xs text-slate-300">
              <div>
                OAuth client configured ({google.client_type || 'Local'}):{' '}
                <span className="font-mono text-slate-400">{google.client_id_preview}</span>
              </div>
              <div className="mt-0.5 text-[11px] text-slate-500">
                Click Sign in with Google to authorize Gmail, Drive, and Calendar locally.
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                disabled={googleBusy}
                onClick={handleGoogleClearCreds}
                className="rounded-lg border border-white/10 px-2.5 py-1.5 text-xs text-slate-400 hover:bg-white/10 hover:text-slate-200"
              >
                Reset Client
              </button>
              <button
                disabled={googleBusy}
                onClick={handleGoogleSignIn}
                className="flex items-center gap-1.5 rounded-lg bg-sky-500 px-3.5 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:opacity-50"
              >
                <LogIn className="h-3.5 w-3.5" />
                {googleBusy ? 'Opening Google...' : 'Sign in with Google'}
              </button>
            </div>
          </div>
        ) : (
          <div className="mt-3 space-y-3">
            <div className="grid gap-3 md:grid-cols-2">
              <label className="flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed border-sky-400/30 bg-[#0b0e18] p-4 text-center text-xs text-slate-300 transition hover:border-sky-400/60 hover:bg-sky-500/8">
                <FileUp className="h-4 w-4 text-sky-400" />
                <span className="font-medium">Upload Google credentials.json</span>
                <span className="text-[10px] text-slate-500">
                  Downloaded from Google Cloud Console (Desktop or Web OAuth Client)
                </span>
                <input
                  type="file"
                  accept=".json,application/json"
                  className="hidden"
                  onChange={(e) => {
                    handleUploadGoogleJson(e.target.files?.[0])
                    e.target.value = ''
                  }}
                />
              </label>

              <div className="space-y-2 rounded-lg border border-white/8 bg-[#0b0e18] p-3">
                <div className="text-[11px] font-medium text-slate-300">
                  Or paste OAuth Client ID &amp; Secret
                </div>
                <input
                  type="text"
                  value={clientId}
                  onChange={(e) => setClientId(e.target.value)}
                  placeholder="Client ID (xxxx.apps.googleusercontent.com)"
                  className="w-full rounded border border-white/10 bg-[#121624] px-2.5 py-1.5 text-xs text-slate-200 outline-none focus:border-sky-400/50"
                />
                <input
                  type="password"
                  value={clientSecret}
                  onChange={(e) => setClientSecret(e.target.value)}
                  placeholder="Client Secret (GOCSPX-...)"
                  className="w-full rounded border border-white/10 bg-[#121624] px-2.5 py-1.5 text-xs text-slate-200 outline-none focus:border-sky-400/50"
                />
                <button
                  disabled={googleBusy || !clientId.trim() || !clientSecret.trim()}
                  onClick={handleSaveManualGoogle}
                  className="w-full rounded-lg bg-sky-500/20 py-1.5 text-xs font-semibold text-sky-200 ring-1 ring-sky-400/30 hover:bg-sky-500/30 disabled:opacity-40"
                >
                  Save Credentials Locally
                </button>
              </div>
            </div>

            {/* Collapsible 2-Minute Setup Guide */}
            <div className="rounded-lg border border-white/8 bg-[#0b0e18]">
              <button
                onClick={() => setShowSetupGuide((v) => !v)}
                className="flex w-full items-center justify-between px-3 py-2 text-left text-xs font-medium text-sky-300"
              >
                <span className="flex items-center gap-1.5">
                  {showSetupGuide ? (
                    <ChevronDown className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5" />
                  )}
                  Quick 2-minute Google Cloud OAuth Setup Guide (Free, Personal Use)
                </span>
              </button>
              {showSetupGuide && (
                <ol className="list-decimal space-y-1.5 border-t border-white/8 px-7 py-3 text-[11px] leading-relaxed text-slate-300">
                  <li>
                    Go to{' '}
                    <a
                      href="https://console.cloud.google.com/apis/dashboard"
                      target="_blank"
                      rel="noreferrer"
                      className="text-sky-300 underline"
                    >
                      Google Cloud Console
                    </a>{' '}
                    and create a free project (e.g. <code>Penelope-Local</code>).
                  </li>
                  <li>
                    Under <strong>APIs &amp; Services → Library</strong>, enable{' '}
                    <strong>Gmail API</strong>, <strong>Google Drive API</strong>, and{' '}
                    <strong>Google Calendar API</strong>.
                  </li>
                  <li>
                    Under <strong>Google Auth Platform → Audience</strong>, choose{' '}
                    <strong>External</strong> and add your Gmail address under{' '}
                    <strong>Test users</strong> (no Google app review needed for personal use!).
                  </li>
                  <li>
                    Under <strong>Clients → Create Client</strong>, choose{' '}
                    <strong>Desktop app</strong> (recommended) or <strong>Web application</strong>.
                    If Web application, add this Authorized Redirect URI:
                    <div className="mt-1 flex items-center gap-2">
                      <code className="rounded bg-white/8 px-2 py-0.5 text-sky-200">
                        {google?.redirect_uri || 'http://127.0.0.1:8790/api/google/callback'}
                      </code>
                      <button
                        onClick={copyRedirectUri}
                        className="flex items-center gap-1 rounded bg-white/10 px-2 py-0.5 text-[10px] text-slate-200 hover:bg-white/15"
                      >
                        <Copy className="h-3 w-3" />
                        {copiedUri ? 'Copied!' : 'Copy'}
                      </button>
                    </div>
                  </li>
                  <li>
                    Download the JSON file and upload it above, then click{' '}
                    <strong>Sign in with Google</strong>.
                  </li>
                </ol>
              )}
            </div>
          </div>
        )}

        {/* Dedicated Private Penelope Drive Folder Box */}
        <div className="mt-4 rounded-lg border border-emerald-500/20 bg-emerald-500/5 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-semibold text-emerald-200">
                Private Google Drive Folder: {settings.penelope_drive_folder_name || 'Penelope'}
              </div>
              <div className="mt-0.5 font-mono text-[10.5px] text-slate-400">
                Folder ID: {settings.penelope_drive_folder_id || '(not set)'}
              </div>
            </div>
            <div className="flex items-center gap-2">
              {settings.penelope_drive_folder_id && (
                <a
                  href={`https://drive.google.com/drive/folders/${settings.penelope_drive_folder_id}`}
                  target="_blank"
                  rel="noreferrer"
                  className="rounded-lg border border-emerald-400/30 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/20"
                >
                  Open in Drive
                </a>
              )}
              {google?.signed_in && (
                <button
                  disabled={googleBusy}
                  onClick={handleVerifyDriveFolder}
                  className="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-white/10 disabled:opacity-50"
                >
                  Audit Privacy
                </button>
              )}
            </div>
          </div>

          <label className="mt-2.5 flex cursor-pointer items-center justify-between border-t border-white/8 pt-2.5 text-xs text-slate-300">
            <span>
              Restrict Penelope&apos;s Google Drive access strictly to this private folder (recommended)
            </span>
            <input
              type="checkbox"
              checked={settings.restrict_drive_to_penelope_folder ?? true}
              onChange={(e) => {
                const next = { ...settings, restrict_drive_to_penelope_folder: e.target.checked }
                setSettings(next)
                save(next)
              }}
              className="accent-emerald-500"
            />
          </label>

          {driveAuditMsg && (
            <div className="mt-2 text-[11px] text-emerald-300">{driveAuditMsg}</div>
          )}
        </div>
      </section>

      {/* Workspace Folder Guardrails */}
      <section className="rounded-xl border border-white/8 bg-[#121624] p-4">
        <h2 className="mb-1 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-300">
          <Shield className="h-3.5 w-3.5 text-emerald-400" />
          Approved Local Folders (File & Shell Tools)
        </h2>
        <p className="mb-3 text-[11px] text-slate-400">
          Penelope can only access files inside these directories (unless Unrestricted Mode is
          enabled). Writes, edits, and PowerShell commands always ask for your inline approval.
        </p>

        <div className="mb-3 flex gap-2">
          <input
            type="text"
            value={newFolder}
            onChange={(e) => setNewFolder(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && addFolder()}
            placeholder="C:\Users\ToddW\Projects"
            className="flex-1 rounded-lg border border-white/10 bg-[#0b0e18] px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-indigo-400/50"
          />
          <button
            onClick={addFolder}
            className="flex items-center gap-1.5 rounded-lg border border-indigo-400/30 bg-indigo-500/15 px-3 py-2 text-xs font-medium text-indigo-200 hover:bg-indigo-500/25"
          >
            <FolderPlus className="h-3.5 w-3.5" />
            Add Folder
          </button>
        </div>

        {settings.allowed_folders.length === 0 ? (
          <div className="rounded-lg border border-white/6 bg-[#0b0e18] px-3 py-2.5 text-xs text-slate-500">
            No approved folders added yet.
          </div>
        ) : (
          <div className="space-y-1.5">
            {settings.allowed_folders.map((folder) => (
              <div
                key={folder}
                className="flex items-center justify-between rounded-lg border border-white/8 bg-[#0b0e18] px-3 py-2"
              >
                <span className="font-mono text-xs text-slate-200">{folder}</span>
                <button
                  onClick={() => removeFolder(folder)}
                  className="rounded p-1 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}

        <div className="mt-4 space-y-2.5 border-t border-white/8 pt-3.5 text-xs">
          <label className="flex cursor-pointer items-center justify-between">
            <span className="text-slate-300">
              Auto-approve read-only tools (list/read/search files, RAG, memory)
            </span>
            <input
              type="checkbox"
              checked={settings.auto_approve_readonly}
              onChange={(e) =>
                setSettings({ ...settings, auto_approve_readonly: e.target.checked })
              }
              className="accent-indigo-500"
            />
          </label>
          <label className="flex cursor-pointer items-center justify-between">
            <span className="text-slate-300">
              Automatically extract durable preferences to local memory
            </span>
            <input
              type="checkbox"
              checked={settings.auto_extract_memory}
              onChange={(e) => setSettings({ ...settings, auto_extract_memory: e.target.checked })}
              className="accent-indigo-500"
            />
          </label>
          <label className="flex cursor-pointer items-center justify-between">
            <span className="text-amber-200">
              Unrestricted filesystem access (allows reading outside listed folders; edits still
              require approval)
            </span>
            <input
              type="checkbox"
              checked={settings.unrestricted_filesystem}
              onChange={(e) =>
                setSettings({ ...settings, unrestricted_filesystem: e.target.checked })
              }
              className="accent-amber-500"
            />
          </label>
        </div>
      </section>

      {/* Local Model Role Assignments */}
      <section className="rounded-xl border border-white/8 bg-[#121624] p-4">
        <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
          Local Model Roles & Parameters
        </h2>
        <div className="grid gap-3 md:grid-cols-2">
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Fast Daily Model</label>
            <select
              value={settings.fast_model}
              onChange={(e) => setSettings({ ...settings, fast_model: e.target.value })}
              className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-2.5 py-2 text-xs text-slate-200"
            >
              {llms.map((m) => (
                <option key={m.model_key} value={m.model_key}>
                  {m.model_key} ({m.size_gb} GB)
                </option>
              ))}
              {!llms.some((m) => m.model_key === settings.fast_model) && (
                <option value={settings.fast_model}>{settings.fast_model}</option>
              )}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Deep Reasoning Model</label>
            <select
              value={settings.smart_model}
              onChange={(e) => setSettings({ ...settings, smart_model: e.target.value })}
              className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-2.5 py-2 text-xs text-slate-200"
            >
              {llms.map((m) => (
                <option key={m.model_key} value={m.model_key}>
                  {m.model_key} ({m.size_gb} GB)
                </option>
              ))}
              {!llms.some((m) => m.model_key === settings.smart_model) && (
                <option value={settings.smart_model}>{settings.smart_model}</option>
              )}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Vision / Screen Model</label>
            <select
              value={settings.vision_model}
              onChange={(e) => setSettings({ ...settings, vision_model: e.target.value })}
              className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-2.5 py-2 text-xs text-slate-200"
            >
              {llms
                .filter((m) => m.vision)
                .map((m) => (
                  <option key={m.model_key} value={m.model_key}>
                    {m.model_key} ({m.size_gb} GB)
                  </option>
                ))}
              {!llms.some((m) => m.model_key === settings.vision_model && m.vision) && (
                <option value={settings.vision_model}>{settings.vision_model}</option>
              )}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Embedding Model</label>
            <select
              value={settings.embedding_model}
              onChange={(e) => setSettings({ ...settings, embedding_model: e.target.value })}
              className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-2.5 py-2 text-xs text-slate-200"
            >
              {embeddings.map((m) => (
                <option key={m.model_key} value={m.model_key}>
                  {m.model_key}
                </option>
              ))}
              {!embeddings.some((m) => m.model_key === settings.embedding_model) && (
                <option value={settings.embedding_model}>{settings.embedding_model}</option>
              )}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">
              Context Window (Tokens)
            </label>
            <select
              value={settings.context_length}
              onChange={(e) =>
                setSettings({ ...settings, context_length: Number(e.target.value) })
              }
              className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-2.5 py-2 text-xs text-slate-200"
            >
              <option value={8192}>8,192 (Lowest VRAM)</option>
              <option value={16384}>16,384 (Recommended for 16 GB)</option>
              <option value={32768}>32,768 (Long Context)</option>
              <option value={65536}>65,536 (Gemma 4 / Qwen 3.5)</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">
              Temperature ({settings.temperature})
            </label>
            <input
              type="range"
              min={0}
              max={1.2}
              step={0.05}
              value={settings.temperature}
              onChange={(e) => setSettings({ ...settings, temperature: Number(e.target.value) })}
              className="mt-2 w-full accent-indigo-500"
            />
          </div>
        </div>

        <div className="mt-4">
          <label className="mb-1 block text-[11px] text-slate-400">Penelope System Prompt</label>
          <textarea
            rows={4}
            value={settings.system_prompt}
            onChange={(e) => setSettings({ ...settings, system_prompt: e.target.value })}
            className="w-full rounded-lg border border-white/10 bg-[#0b0e18] p-2.5 text-xs text-slate-200 outline-none focus:border-indigo-400/50"
          />
        </div>
      </section>

      {/* Web Search Provider (Opt-In Only) */}
      <section className="rounded-xl border border-white/8 bg-[#121624] p-4">
        <h2 className="mb-1 text-xs font-semibold uppercase tracking-wider text-slate-300">
          Web Search Provider (Only Active When Web: ON)
        </h2>
        <p className="mb-3 text-[11px] text-slate-400">
          Penelope stays strictly offline until you toggle <strong>Web: ON</strong> in the top bar.
          All AI reasoning still runs 100% on your local LM Studio models.
        </p>
        <div className="grid gap-3 md:grid-cols-2">
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Search Engine Backend</label>
            <select
              value={settings.web_search_provider || 'auto'}
              onChange={(e) => setSettings({ ...settings, web_search_provider: e.target.value })}
              className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-2.5 py-2 text-xs text-slate-200"
            >
              <option value="auto">Built-in Free Multi-Engine (No API Key)</option>
              <option value="brave_api">Brave Search API (API Key)</option>
              <option value="tavily_api">Tavily Search API (API Key)</option>
              <option value="searxng">Self-Hosted SearXNG (Local URL)</option>
            </select>
          </div>
          {settings.web_search_provider === 'brave_api' && (
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Brave Search API Key</label>
              <input
                type="password"
                value={settings.brave_api_key || ''}
                onChange={(e) => setSettings({ ...settings, brave_api_key: e.target.value })}
                placeholder="BSA..."
                className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-3 py-2 text-xs text-slate-200 outline-none focus:border-indigo-400/50"
              />
            </div>
          )}
          {settings.web_search_provider === 'tavily_api' && (
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Tavily API Key</label>
              <input
                type="password"
                value={settings.tavily_api_key || ''}
                onChange={(e) => setSettings({ ...settings, tavily_api_key: e.target.value })}
                placeholder="tvly-..."
                className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-3 py-2 text-xs text-slate-200 outline-none focus:border-indigo-400/50"
              />
            </div>
          )}
          {settings.web_search_provider === 'searxng' && (
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">SearXNG Base URL</label>
              <input
                type="text"
                value={settings.searxng_url || ''}
                onChange={(e) => setSettings({ ...settings, searxng_url: e.target.value })}
                placeholder="http://127.0.0.1:8888"
                className="w-full rounded-lg border border-white/10 bg-[#0b0e18] px-3 py-2 text-xs text-slate-200 outline-none focus:border-indigo-400/50"
              />
            </div>
          )}
        </div>
      </section>

      {/* Audit Log */}
      <section className="rounded-xl border border-white/8 bg-[#121624] p-4">
        <h2 className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-300">
          <History className="h-3.5 w-3.5 text-slate-400" />
          Recent Tool Audit Log
        </h2>
        {audit.length === 0 ? (
          <div className="text-xs text-slate-500">No tool executions logged yet.</div>
        ) : (
          <div className="max-h-56 space-y-1.5 overflow-y-auto">
            {audit.map((entry) => (
              <div
                key={entry.id}
                className="flex items-center justify-between gap-2 rounded-lg bg-[#0b0e18] px-3 py-2 text-[11px]"
              >
                <div className="min-w-0">
                  <span className="font-mono font-semibold text-indigo-300">
                    {entry.tool_name}
                  </span>{' '}
                  <span className="text-slate-400">
                    {JSON.stringify(entry.arguments).slice(0, 120)}
                  </span>
                </div>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                    entry.decision === 'denied' || entry.decision === 'timed_out'
                      ? 'bg-rose-500/15 text-rose-300'
                      : 'bg-emerald-500/15 text-emerald-300'
                  }`}
                >
                  {entry.decision}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
