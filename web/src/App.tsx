import { useCallback, useEffect, useState } from 'react'
import BrainView from './components/BrainView'
import { AddToBrain, BrainList } from './components/Brains'
import OutputTabs from './components/OutputTabs'
import ProjectList from './components/ProjectList'
import ResearchForm from './components/ResearchForm'
import RunList from './components/RunList'
import RunView from './components/RunView'
import {
  commandRun,
  errorText,
  forgetRun,
  getConfig,
  listBrains,
  listProjects,
  resumeProject,
  startResearch,
  type ConfigResponse,
  type Project,
  type ResearchRequest,
  type SharedBrain,
} from './lib/api'
import { useRuns, type Command, type Run } from './lib/runs'

const SIDEBAR_KEY = 'researchkit.sidebar'

// What is open is in the address: a reload, the back button and a second tab
// all find it again.
type View = { kind: 'run' | 'project' | 'brain'; name: string } | null

function readView(): View {
  const [, kind, name] = /^#\/(run|project|brain)\/(.+)$/.exec(window.location.hash) ?? []
  return kind && name
    ? { kind: kind as 'run' | 'project' | 'brain', name: decodeURIComponent(name) }
    : null
}

const buttonClass =
  'rounded-lg bg-orange-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-orange-500 ' +
  'disabled:cursor-not-allowed disabled:opacity-50'

/** A project whose research stopped half-way, wherever it was started. */
function Unfinished({
  project,
  onContinue,
}: {
  project: Project
  onContinue: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const missing = project.missing_parts ?? 0
  if (project.is_running) {
    return <p className="mb-4 text-sm text-neutral-500">This research is running right now.</p>
  }
  return (
    <div
      className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border
        border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900
        dark:bg-amber-950 dark:text-amber-200"
    >
      <p className="min-w-0 flex-1 basis-64">
        {missing > 0
          ? `This research is not complete: ${missing} of its parts ${missing === 1 ? 'has' : 'have'} no result.`
          : 'This research was never finished.'}{' '}
        Continuing keeps what is done.
      </p>
      <button
        type="button"
        className={buttonClass}
        disabled={busy}
        onClick={() => {
          setBusy(true)
          void onContinue().finally(() => setBusy(false))
        }}
      >
        Continue
      </button>
    </div>
  )
}

export default function App() {
  const [config, setConfig] = useState<ConfigResponse | null>(null)
  const [apiDown, setApiDown] = useState(false)
  const [projects, setProjects] = useState<Project[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  const [view, setView] = useState<View>(readView)
  const [brains, setBrains] = useState<SharedBrain[]>([])
  const [sidebarOpen, setSidebarOpen] = useState(
    () => localStorage.getItem(SIDEBAR_KEY) !== 'closed',
  )
  const { runs, error: runsError, refresh: refreshRuns } = useRuns()

  const open = useCallback((next: View) => {
    window.location.hash = next ? `/${next.kind}/${encodeURIComponent(next.name)}` : ''
    setView(next)
    setNotice(null)
  }, [])

  useEffect(() => {
    const onHash = () => setView(readView())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  // The tab says how many are still going while you are elsewhere.
  const active = runs.filter((r) => r.active).length
  useEffect(() => {
    document.title = active > 0 ? `(${active}) researchkit` : 'researchkit'
  }, [active])

  // Brains are optional (brainkit may be missing): a failed list is just empty.
  const refreshBrains = useCallback(() => {
    listBrains().then(setBrains, () => setBrains([]))
  }, [])

  const refreshProjects = useCallback(() => {
    listProjects().then(setProjects, () => undefined)
  }, [])

  const loadInitial = useCallback(async () => {
    try {
      const [cfg, projs] = await Promise.all([getConfig(), listProjects()])
      setConfig(cfg)
      setProjects(projs)
      setApiDown(false)
      void refreshRuns()
    } catch {
      setApiDown(true)
    }
  }, [refreshRuns])

  useEffect(() => {
    // Inline promise chain: state is only set from the async callbacks.
    let cancelled = false
    Promise.all([getConfig(), listProjects()]).then(
      ([cfg, projs]) => {
        if (cancelled) return
        setConfig(cfg)
        setProjects(projs)
        setApiDown(false)
      },
      () => {
        if (!cancelled) setApiDown(true)
      },
    )
    listBrains().then(
      (list) => {
        if (!cancelled) setBrains(list)
      },
      () => undefined,
    )
    return () => {
      cancelled = true
    }
  }, [])

  function toggleSidebar() {
    setSidebarOpen((open) => {
      localStorage.setItem(SIDEBAR_KEY, open ? 'closed' : 'open')
      return !open
    })
  }

  /** Start a run; the reason when the server refused it, null when it runs. */
  async function startRun(request: ResearchRequest): Promise<string | null> {
    try {
      const { run_id } = await startResearch(request)
      await refreshRuns()
      open({ kind: 'run', name: run_id })
      return null
    } catch (e) {
      return errorText(e)
    }
  }

  async function sendCommand(run: Run, command: Command): Promise<void> {
    setNotice(null)
    try {
      await commandRun(run.id, command)
    } catch (e) {
      setNotice(errorText(e))
    }
    await refreshRuns()
  }

  async function removeRun(run: Run): Promise<void> {
    try {
      await forgetRun(run.id)
      open(null)
    } catch (e) {
      setNotice(errorText(e))
    }
    await refreshRuns()
  }

  async function continueProject(name: string): Promise<void> {
    try {
      const { run_id } = await resumeProject(name)
      await refreshRuns()
      open({ kind: 'run', name: run_id })
    } catch (e) {
      setNotice(errorText(e))
    }
  }

  function onRunEnd() {
    void refreshRuns()
    refreshProjects()
    refreshBrains()
  }

  const down = apiDown || runsError !== null
  const selectedRun = view?.kind === 'run' ? runs.find((r) => r.id === view.name) : undefined
  const selectedProject =
    view?.kind === 'project' ? projects.find((p) => p.name === view.name) : undefined

  const card =
    'rounded-xl border border-neutral-200 bg-white p-5 shadow-sm ' +
    'dark:border-neutral-800 dark:bg-neutral-900/50'

  return (
    <div className="min-h-screen bg-neutral-50 text-neutral-900 dark:bg-neutral-950 dark:text-neutral-100">
      <header className="border-b border-neutral-200 bg-white dark:border-neutral-800 dark:bg-neutral-900/50">
        <div className="flex items-center justify-between px-4 py-3">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={toggleSidebar}
              aria-label="Toggle projects sidebar"
              aria-expanded={sidebarOpen}
              className="rounded-lg border border-neutral-300 px-2.5 py-1.5 text-sm
                hover:bg-neutral-100 dark:border-neutral-700 dark:hover:bg-neutral-800"
            >
              ☰
            </button>
            <span className="text-xl font-bold tracking-tight">
              research<span className="text-orange-600 dark:text-orange-400">kit</span>
            </span>
            <span className="hidden text-sm text-neutral-500 sm:inline">
              define a topic, research everywhere
            </span>
          </div>
          <a
            href="https://github.com/Paldom/researchkit"
            target="_blank"
            rel="noreferrer"
            className="text-sm text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100"
          >
            GitHub
          </a>
        </div>
      </header>

      {down && (
        <div
          role="alert"
          className="border-b border-red-200 bg-red-50 px-4 py-3 text-center text-sm
            text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300"
        >
          {runsError ?? 'Cannot reach the researchkit server.'} This page catches up as soon as it
          answers.{' '}
          <button
            type="button"
            onClick={() => void loadInitial()}
            className="font-medium underline"
          >
            Retry
          </button>
        </div>
      )}

      <div className="flex">
        {sidebarOpen && (
          <>
            {/* mobile: overlay drawer with backdrop; desktop: static column */}
            <div
              className="fixed inset-0 z-20 bg-black/40 lg:hidden"
              onClick={toggleSidebar}
              aria-hidden="true"
            />
            <aside
              className="fixed inset-y-0 left-0 z-30 w-72 shrink-0 overflow-y-auto border-r
                border-neutral-200 bg-white p-4 dark:border-neutral-800 dark:bg-neutral-900
                lg:static lg:z-auto lg:bg-transparent lg:dark:bg-transparent"
            >
              <ProjectList
                projects={projects}
                selected={view?.kind === 'project' ? view.name : null}
                onSelect={(name) => open({ kind: 'project', name })}
              />
              <BrainList
                brains={brains}
                selected={view?.kind === 'brain' ? view.name : null}
                onSelect={(name) => open({ kind: 'brain', name })}
                onChanged={refreshBrains}
              />
            </aside>
          </>
        )}

        <main className="min-w-0 flex-1 px-4 py-6">
          {/* centered reading frame */}
          <div className="mx-auto max-w-[980px] space-y-6">
            {notice && (
              <p
                role="alert"
                className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700
                  dark:border-red-900 dark:bg-red-950 dark:text-red-300"
              >
                {notice}
              </p>
            )}

            {runs.length > 0 && (
              <div className={card}>
                <RunList
                  runs={runs}
                  selected={selectedRun?.id ?? null}
                  onSelect={(id) => open({ kind: 'run', name: id })}
                  onCommand={sendCommand}
                />
              </div>
            )}

            {selectedRun && (
              <div className={card}>
                <RunView
                  key={selectedRun.id}
                  run={selectedRun}
                  onCommand={sendCommand}
                  onOpenProject={(name) => open({ kind: 'project', name })}
                  onForget={(run) => void removeRun(run)}
                  onEnd={onRunEnd}
                />
              </div>
            )}

            {view?.kind === 'brain' && (
              <div className={card}>
                <h2 className="mb-3 text-lg font-semibold">Brain: {view.name}</h2>
                <BrainView key={view.name} name={view.name} shared />
              </div>
            )}

            {view?.kind === 'project' && (
              <div className={card}>
                {selectedProject?.resumable && (
                  <Unfinished
                    key={view.name}
                    project={selectedProject}
                    onContinue={() => continueProject(view.name)}
                  />
                )}
                <AddToBrain
                  key={`brain-${view.name}`}
                  project={view.name}
                  brains={brains}
                  onAdded={refreshBrains}
                />
                <OutputTabs name={view.name} />
              </div>
            )}

            {config && (
              <div className={card}>
                <ResearchForm
                  config={config}
                  onSubmit={startRun}
                  brains={brains.map((b) => b.name)}
                  onBrainsChanged={refreshBrains}
                  activeTopics={runs.filter((r) => r.active).map((r) => r.topic)}
                />
              </div>
            )}
          </div>
        </main>
      </div>
    </div>
  )
}
