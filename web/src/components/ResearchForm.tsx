import { useRef, useState, type FormEvent } from 'react'
import {
  BRAIN_NAME,
  createBrain,
  improveTopic,
  setActivePreset,
  type ConfigResponse,
  type ResearchRequest,
  type UserFile,
} from '../lib/api'

const MAX_DAYS = 365
const MAX_TOPIC_CHARS = 500 // the server's limit
const DAY_PRESETS = [7, 30, 90, 180, 365]

const SOURCE_TABS = ['Files', 'Links', 'Text'] as const
type SourceTab = (typeof SOURCE_TABS)[number]

// Fallback when the backend predates preset_providers: the six CLI
// harnesses plus every keyless provider (models.yaml's harness preset).
const HARNESS_FALLBACK = [
  'openai',
  'gemini',
  'grok',
  'claude',
  'kimi',
  'glm',
  'hackernews',
  'skillsh',
  'arxiv',
  'stackexchange',
  'openalex',
]

const FILE_PATTERN = /\.(md|markdown|txt|rst)$/i
const MAX_FILES = 10
const MAX_FILE_BYTES = 200 * 1024
const MAX_TEXT_CHARS = 100_000

// ponytail: FileReader over file.text() — same result, also works in jsdom.
function readFileText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as string)
    reader.onerror = () => reject(reader.error ?? new Error(`Failed to read ${file.name}`))
    reader.readAsText(file)
  })
}

const toggle = (name: string) => (prev: string[]) =>
  prev.includes(name) ? prev.filter((x) => x !== name) : [...prev, name]

const splitLines = (value: string) =>
  value
    .split('\n')
    .map((s) => s.trim())
    .filter(Boolean)

interface Props {
  config: ConfigResponse
  // Resolves to the reason when the run could not be started, null when it runs.
  onSubmit: (request: ResearchRequest) => Promise<string | null>
  // The brains a run can feed: brainkit workspaces and shared brains.
  brains?: string[]
  // Called after a brain was created here, so the rest of the page lists it.
  onBrainsChanged?: () => void
  // Topics being researched right now: starting one again is probably a slip.
  activeTopics?: string[]
}

const NEW_BRAIN = '\u0000new'

const BRAIN_KEY = 'researchkit.brain'

/** A fresh id, also on a page served over plain http from another machine. */
function newRequestId(): string {
  return typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`
}

/** The brain used last time ('' = none): offered first, never preselected.
 * A preselected one sent a whole research into the wrong brain. */
export function rememberedBrain(): string {
  try {
    return localStorage.getItem(BRAIN_KEY) ?? ''
  } catch {
    return ''
  }
}

export function rememberBrain(name: string): void {
  try {
    localStorage.setItem(BRAIN_KEY, name)
  } catch {
    // Private mode: the choice lasts for this visit only.
  }
}

export default function ResearchForm({
  config,
  onSubmit,
  brains = [],
  onBrainsChanged,
  activeTopics = [],
}: Props) {
  const [topic, setTopic] = useState('')
  const [days, setDays] = useState(7)
  const [providers, setProviders] = useState<string[]>(config.default_providers)
  const [preset, setPreset] = useState(config.active_preset)
  const [boost, setBoost] = useState(false)
  const [harness, setHarness] = useState(false)
  const [includeRaw, setIncludeRaw] = useState(true)
  const [siteResearch, setSiteResearch] = useState(true)
  const [sites, setSites] = useState<string[]>(config.default_sites)
  const [chosenBrain, setChosenBrain] = useState('')
  const [lastBrain, setLastBrain] = useState(rememberedBrain)
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  // Kept until the server has answered: pressing again after a lost answer
  // finds the run that was started instead of starting a second one.
  const requestId = useRef<string | null>(null)
  // Brains created here, offered at once: the parent's list arrives a moment later.
  const [createdBrains, setCreatedBrains] = useState<string[]>([])
  const [newBrain, setNewBrain] = useState<string | null>(null) // null = not creating
  const [brainError, setBrainError] = useState<string | null>(null)
  const [improving, setImproving] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const [sourceTab, setSourceTab] = useState<SourceTab>('Files')
  const [files, setFiles] = useState<UserFile[]>([])
  const [fileError, setFileError] = useState<string | null>(null)
  const [userUrls, setUserUrls] = useState('')
  const [userText, setUserText] = useState('')
  const fileInputRef = useRef<HTMLInputElement>(null)

  const daysValid = Number.isFinite(days) && days >= 1 && days <= MAX_DAYS
  // Only a brain that still exists is used: a remembered one may be gone.
  const known = [...brains, ...createdBrains.filter((b) => !brains.includes(b))]
  const allBrains = known.includes(lastBrain)
    ? [lastBrain, ...known.filter((b) => b !== lastBrain)]
    : known
  const brainName = allBrains.includes(chosenBrain) ? chosenBrain : ''
  const newBrainValid = newBrain !== null && BRAIN_NAME.test(newBrain.trim())

  async function handleCreateBrain() {
    if (newBrain === null || !newBrainValid) return
    const name = newBrain.trim()
    setBrainError(null)
    try {
      if (!allBrains.includes(name)) {
        await createBrain(name)
        setCreatedBrains((prev) => [...prev, name])
        onBrainsChanged?.()
      }
      setChosenBrain(name)
      setNewBrain(null)
    } catch {
      setBrainError('Could not create the brain.')
    }
  }
  const sourcesDisabled = boost || submitting
  const alreadyRunning = activeTopics.includes(topic.trim())
  const harnessAvailable = config.presets.includes('harness')
  // ponytail: harness overrides are derived, not stored — toggling off restores prior selections.
  const harnessProviders = config.preset_providers?.harness?.length
    ? config.preset_providers.harness
    : HARNESS_FALLBACK
  const effectiveProviders = harness ? harnessProviders : providers
  const effectiveSiteResearch = harness ? false : siteResearch

  async function handleImprove() {
    setImproving(true)
    setActionError(null)
    try {
      setTopic((await improveTopic(topic.trim())).topic)
    } catch {
      setActionError('Failed to improve the topic.')
    } finally {
      setImproving(false)
    }
  }

  async function handlePresetChange(next: string) {
    setPreset(next)
    setActionError(null)
    try {
      setPreset((await setActivePreset(next)).active_preset)
    } catch {
      setActionError('Failed to switch the preset.')
    }
  }

  async function addFiles(incoming: File[]) {
    const problems: string[] = []
    const accepted: UserFile[] = []
    let room = MAX_FILES - files.length
    for (const file of incoming) {
      if (!FILE_PATTERN.test(file.name)) {
        problems.push(`${file.name}: only .md, .markdown, .txt, .rst files are accepted.`)
        continue
      }
      if (file.size > MAX_FILE_BYTES) {
        problems.push(`${file.name}: larger than 200 KB.`)
        continue
      }
      if (room <= 0) {
        problems.push(`Limit of ${MAX_FILES} files reached.`)
        break
      }
      try {
        accepted.push({ name: file.name, content: await readFileText(file) })
        room--
      } catch {
        problems.push(`${file.name}: could not be read.`)
      }
    }
    if (accepted.length > 0) setFiles((prev) => [...prev, ...accepted])
    setFileError(problems.length > 0 ? problems.join(' ') : null)
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (submitting || !topic.trim() || effectiveProviders.length === 0 || !daysValid) return
    requestId.current ??= newRequestId()
    setSubmitting(true)
    setSubmitError(null)
    const refused = await onSubmit({
      request_id: requestId.current,
      topic: topic.trim(),
      days,
      providers: effectiveProviders,
      preset: harness ? 'harness' : preset,
      // ponytail: sources fixed to the tool's default pair; add a control when the API grows more.
      sources: ['social', 'web'],
      include_raw: includeRaw,
      site_research: effectiveSiteResearch,
      // ponytail: always send the explicit selection; server defaults never have to guess.
      site_research_sites: sites,
      boost,
      user_files: files,
      user_urls: splitLines(userUrls),
      user_texts: userText.trim() ? [userText.slice(0, MAX_TEXT_CHARS)] : [],
      brain: brainName || null,
    })
    setSubmitting(false)
    if (refused !== null) {
      setSubmitError(refused)
      return
    }
    requestId.current = null
    if (brainName) {
      rememberBrain(brainName)
      setLastBrain(brainName)
    }
    // The settings stay for the next one; what made this run what it is goes.
    setTopic('')
    setChosenBrain('')
    setFiles([])
    setUserUrls('')
    setUserText('')
  }

  const inputClass =
    'rounded-lg border border-neutral-300 bg-white px-3 py-2 text-sm ' +
    'focus:border-orange-500 focus:outline-none disabled:opacity-50 ' +
    'dark:border-neutral-700 dark:bg-neutral-900'
  const smallButtonClass =
    'rounded-lg border border-neutral-300 px-2.5 py-1 text-xs font-medium hover:bg-neutral-100 ' +
    'disabled:cursor-not-allowed disabled:opacity-50 dark:border-neutral-700 dark:hover:bg-neutral-800'

  const sourceCounts: Record<SourceTab, number> = {
    Files: files.length,
    Links: splitLines(userUrls).length,
    Text: userText.trim() ? 1 : 0,
  }

  return (
    <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
      <h2 className="text-lg font-semibold">New research</h2>
      <div>
        <div className="mb-1 flex items-center justify-between">
          <label htmlFor="topic" className="text-sm font-medium">
            Topic
          </label>
          <button
            type="button"
            onClick={() => void handleImprove()}
            disabled={improving || !topic.trim()}
            className={smallButtonClass}
          >
            {improving ? 'Improving…' : 'Improve topic'}
          </button>
        </div>
        <textarea
          id="topic"
          required
          rows={3}
          maxLength={MAX_TOPIC_CHARS}
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
          placeholder="e.g. What are people saying about AI agents in production?"
          className={`w-full ${inputClass}`}
        />
        {topic.length > MAX_TOPIC_CHARS - 100 && (
          <p className="text-xs text-neutral-500">
            {topic.length} of {MAX_TOPIC_CHARS} characters
          </p>
        )}
      </div>

      <div className="flex items-start gap-4">
        <div className="min-w-0 flex-1">
          <label htmlFor="days" className="mb-1 block text-sm font-medium">
            Days
          </label>
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              id="days"
              type="number"
              required
              min={1}
              max={MAX_DAYS}
              value={Number.isNaN(days) ? '' : days}
              onChange={(e) => setDays(e.target.valueAsNumber)}
              className={`w-24 ${inputClass}`}
            />
            {DAY_PRESETS.map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setDays(d)}
                aria-pressed={days === d}
                className={`rounded-full px-2.5 py-1 text-xs font-medium ${
                  days === d
                    ? 'bg-orange-600 text-white'
                    : 'border border-neutral-300 text-neutral-600 hover:bg-neutral-100 ' +
                      'dark:border-neutral-700 dark:text-neutral-400 dark:hover:bg-neutral-800'
                }`}
              >
                {d}
              </button>
            ))}
          </div>
          <p className="mt-1 text-xs text-neutral-500">lookback window, up to 365</p>
        </div>
        <div className="w-36 shrink-0">
          <label htmlFor="preset" className="mb-1 block text-sm font-medium">
            Preset
          </label>
          <select
            id="preset"
            value={harness ? 'harness' : preset}
            disabled={harness}
            onChange={(e) => void handlePresetChange(e.target.value)}
            className={`w-full ${inputClass}`}
          >
            {config.presets.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div>
        <label htmlFor="brain" className="mb-1 block text-sm font-medium">
          Brain
        </label>
        <select
          id="brain"
          value={newBrain !== null ? NEW_BRAIN : brainName}
          onChange={(e) => {
            setBrainError(null)
            if (e.target.value === NEW_BRAIN) {
              setNewBrain('')
            } else {
              setNewBrain(null)
              setChosenBrain(e.target.value)
            }
          }}
          className={`w-64 ${inputClass}`}
        >
          <option value="">None (keep this run out of every brain)</option>
          {allBrains.map((b) => (
            <option key={b} value={b}>
              {b === lastBrain ? `${b} (used last)` : b}
            </option>
          ))}
          <option value={NEW_BRAIN}>+ New brain…</option>
        </select>
        {newBrain !== null && (
          <span className="ml-2 inline-flex gap-1.5">
            <input
              aria-label="New brain name"
              autoFocus
              value={newBrain}
              onChange={(e) => setNewBrain(e.target.value)}
              onKeyDown={(e) => {
                // Enter creates the brain; it must not start the research.
                if (e.key === 'Enter') {
                  e.preventDefault()
                  void handleCreateBrain()
                }
              }}
              placeholder="lowercase-name"
              className={`w-40 ${inputClass}`}
            />
            <button
              type="button"
              onClick={() => void handleCreateBrain()}
              disabled={!newBrainValid}
              className={smallButtonClass}
            >
              Create
            </button>
          </span>
        )}
        {brainError && (
          <p role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">
            {brainError}
          </p>
        )}
        <p className="mt-1 text-xs text-neutral-500">
          {brainName
            ? `this run starts from what ${brainName} already knows and is saved into it when it finishes`
            : 'this run is not saved into a brain; you can add it to one afterwards'}
        </p>
      </div>

      {harnessAvailable && (
        <div>
          <label className="flex items-center gap-1.5 text-sm font-medium">
            <input
              type="checkbox"
              checked={harness}
              onChange={(e) => setHarness(e.target.checked)}
              className="accent-orange-600"
            />
            Harness only (no API keys)
          </label>
          <p className="mt-1 text-xs text-neutral-500">
            Runs on logged-in CLI subscriptions (Claude Code, Codex, Antigravity, Grok CLI, Kimi
            Code CLI).
          </p>
        </div>
      )}

      <fieldset>
        <legend className="mb-1 text-sm font-medium">Providers</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {config.providers.map((p) => (
            <label key={p} className="flex items-center gap-1.5 text-sm">
              <input
                type="checkbox"
                checked={effectiveProviders.includes(p)}
                disabled={harness}
                onChange={() => setProviders(toggle(p))}
                className="accent-orange-600"
              />
              {p}
            </label>
          ))}
        </div>
        {effectiveProviders.length === 0 && (
          <p className="mt-1 text-xs text-red-600 dark:text-red-400">
            Select at least one provider.
          </p>
        )}
      </fieldset>

      <div>
        <label className="flex items-center gap-1.5 text-sm font-medium">
          <input
            type="checkbox"
            checked={boost}
            onChange={(e) => setBoost(e.target.checked)}
            className="accent-orange-600"
          />
          Boost (LLM council)
          {harness && (
            <span className="text-xs font-normal text-neutral-500">
              (recommended with harness mode)
            </span>
          )}
        </label>
        <p className="mt-1 text-xs text-neutral-500">
          Council refines the topic and may fan out into parallel sub-projects with a super-summary.
          Custom sources are ignored.
        </p>
      </div>

      <div className="flex flex-wrap gap-x-6 gap-y-2">
        <label className="flex items-center gap-1.5 text-sm">
          <input
            type="checkbox"
            checked={includeRaw}
            onChange={(e) => setIncludeRaw(e.target.checked)}
            className="accent-orange-600"
          />
          Include raw provider outputs
        </label>
        <label className="flex items-center gap-1.5 text-sm">
          <input
            type="checkbox"
            checked={effectiveSiteResearch}
            disabled={harness}
            onChange={(e) => setSiteResearch(e.target.checked)}
            className="accent-orange-600"
          />
          Site research
        </label>
      </div>

      {effectiveSiteResearch && config.connectors.length > 0 && (
        <fieldset className="ml-6">
          <legend className="mb-1 text-sm font-medium">Sites</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {config.connectors.map((c) => (
              <label key={c} className="flex items-center gap-1.5 text-sm">
                <input
                  type="checkbox"
                  checked={sites.includes(c)}
                  onChange={() => setSites(toggle(c))}
                  className="accent-orange-600"
                />
                {c}
              </label>
            ))}
          </div>
        </fieldset>
      )}

      <div>
        <p className="mb-1 text-sm font-medium">Custom sources</p>
        <div className="mb-2 inline-flex gap-0.5 rounded-lg border border-neutral-300 p-0.5 dark:border-neutral-700">
          {SOURCE_TABS.map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setSourceTab(t)}
              disabled={sourcesDisabled}
              aria-pressed={t === sourceTab}
              className={`rounded-md px-3 py-1 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50 ${
                t === sourceTab
                  ? 'bg-orange-600 text-white'
                  : 'text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100'
              }`}
            >
              {t}
              {sourceCounts[t] > 0 ? ` (${sourceCounts[t]})` : ''}
            </button>
          ))}
        </div>

        {sourceTab === 'Files' && (
          <div>
            <div
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                if (!sourcesDisabled) void addFiles(Array.from(e.dataTransfer.files))
              }}
              className="rounded-lg border-2 border-dashed border-neutral-300 p-4 text-center
                text-sm text-neutral-500 dark:border-neutral-700"
            >
              Drag documents here, or{' '}
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={sourcesDisabled}
                className="font-medium text-orange-600 underline disabled:cursor-not-allowed
                  disabled:opacity-50 dark:text-orange-400"
              >
                browse
              </button>
              <p className="mt-1 text-xs">.md, .markdown, .txt, .rst — max 10 files, 200 KB each</p>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept=".md,.markdown,.txt,.rst"
                aria-label="Add files"
                disabled={sourcesDisabled}
                className="hidden"
                onChange={(e) => {
                  void addFiles(Array.from(e.target.files ?? []))
                  e.target.value = ''
                }}
              />
            </div>
            {fileError && (
              <p role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">
                {fileError}
              </p>
            )}
            {files.length > 0 && (
              <ul className="mt-2 space-y-1">
                {files.map((f, i) => (
                  <li
                    key={`${f.name}-${i}`}
                    className="flex items-center justify-between rounded-lg bg-neutral-100 px-3
                      py-1.5 text-sm dark:bg-neutral-800"
                  >
                    <span className="min-w-0 truncate">
                      {f.name}{' '}
                      <span className="text-xs text-neutral-500">
                        ({Math.max(1, Math.round(f.content.length / 1024))} KB)
                      </span>
                    </span>
                    <button
                      type="button"
                      onClick={() => setFiles(files.filter((_, idx) => idx !== i))}
                      disabled={sourcesDisabled}
                      aria-label={`Remove ${f.name}`}
                      className="ml-2 text-neutral-500 hover:text-red-600"
                    >
                      ✕
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {sourceTab === 'Links' && (
          <div>
            <label htmlFor="urls" className="mb-1 block text-xs text-neutral-500">
              URLs (one per line)
            </label>
            <textarea
              id="urls"
              rows={3}
              value={userUrls}
              onChange={(e) => setUserUrls(e.target.value)}
              disabled={sourcesDisabled}
              placeholder="https://example.com/post"
              className={`w-full ${inputClass}`}
            />
          </div>
        )}

        {sourceTab === 'Text' && (
          <div>
            <label htmlFor="freeform" className="mb-1 block text-xs text-neutral-500">
              Free-form context
            </label>
            <textarea
              id="freeform"
              rows={4}
              maxLength={MAX_TEXT_CHARS}
              value={userText}
              onChange={(e) => setUserText(e.target.value)}
              disabled={sourcesDisabled}
              placeholder="Paste context…"
              className={`w-full ${inputClass}`}
            />
          </div>
        )}
      </div>

      {actionError && (
        <p role="alert" className="text-xs text-red-600 dark:text-red-400">
          {actionError}
        </p>
      )}

      {submitError && (
        <p
          role="alert"
          className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700
            dark:border-red-900 dark:bg-red-950 dark:text-red-300"
        >
          Not started: {submitError}
        </p>
      )}
      {alreadyRunning && (
        <p role="status" className="text-sm text-amber-800 dark:text-amber-300">
          This topic is being researched right now. Starting it again pays for it twice.
        </p>
      )}

      <button
        type="submit"
        disabled={
          submitting ||
          !topic.trim() ||
          effectiveProviders.length === 0 ||
          !daysValid ||
          newBrain !== null
        }
        className="rounded-lg bg-orange-600 px-4 py-2 text-sm font-medium text-white
          hover:bg-orange-500 disabled:cursor-not-allowed disabled:opacity-50"
      >
        {submitting
          ? 'Starting…'
          : `${alreadyRunning ? 'Start it again' : 'Start research'}${
              brainName ? ` and save to ${brainName}` : ''
            }`}
      </button>
    </form>
  )
}
