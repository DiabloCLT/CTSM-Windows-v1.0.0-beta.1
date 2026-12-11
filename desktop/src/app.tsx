import { Activity, Archive, Blocks, CalendarClock, Globe2, LayoutDashboard, Link2, Server, Settings2, Terminal, Users } from "lucide-react"
import { AnimatePresence, LayoutGroup, MotionConfig, motion } from "motion/react"
import { getCurrentWindow } from "@tauri-apps/api/window"
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react"
import { call, cn, openProfile, states, type Poll, type Run, type Sample } from "./lib"
import { Button } from "./components/ui/button"
import { Console } from "./console"
import { appendSample, monitor } from "./monitoring"
import { panel, quick, spring } from "./animation"
import { Skeleton } from "./components/ui/surfaces"

const Dashboard = lazy(() => import("./telemetry").then(module => ({ default: module.Dashboard })))
const Hardware = lazy(() => import("./telemetry").then(module => ({ default: module.Hardware })))
const Mods = lazy(() => import("./mods"))
const Operations = lazy(() => import("./operations"))
const Admin = lazy(() => import("./admin"))

const routes = [
  ["overview", "Visão geral", LayoutDashboard], ["console", "Console", Terminal],
  ["hardware", "Hardware", Activity], ["players", "Jogadores", Users],
  ["mods", "Mods", Blocks], ["worlds", "Mundos", Globe2], ["backups", "Backups", Archive],
  ["integrations", "Integrações", Link2], ["operations", "Operações", CalendarClock], ["settings", "Configurações", Settings2],
] as const
type Route = typeof routes[number][0]

export function App() {
  const [page, setPage] = useState<Route>("overview")
  const [shot, setShot] = useState<Poll>()
  const [connection, setConnection] = useState<"waiting" | "ok" | "error">("waiting")
  const [connectionError, setConnectionError] = useState("")
  const [samples, setSamples] = useState<Sample[]>([])
  const [logs, setLogs] = useState<[number, string][]>([])
  const [history, setHistory] = useState<string[]>([])
  const [notice, setNotice] = useState<{ message: string; error: boolean; warning?: boolean }>()
  const [busy, setBusy] = useState(false)
  const screen = useRef<HTMLElement>(null)
  const lock = useRef(false)
  const timeout = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const pending = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const mounted = useRef(true)
  const initialPoll = useRef(true)

  const notify = useCallback((message: string, error = false, warning = false) => {
    if (!mounted.current) return
    clearTimeout(timeout.current)
    setNotice({ message, error, warning })
    timeout.current = setTimeout(() => setNotice(undefined), error ? 10000 : 3500)
  }, [])

  const run = useCallback<Run>(async (action, data) => {
    if (lock.current) return false
    lock.current = true
    setBusy(true)
    pending.current = setTimeout(() => notify("Operação ainda em andamento."), 10000)
    try {
      await call(action, data)
      notify(action === "backup" ? "Backup solicitado. Acompanhe o andamento em Backups." :
        action === "player_action" ? "Comando enviado ao Minecraft." : "Operação concluída.")
      return true
    } catch (error) {
      notify(String(error), true)
      return false
    } finally {
      clearTimeout(pending.current)
      lock.current = false
      if (mounted.current) setBusy(false)
    }
  }, [notify])

  useEffect(() => monitor(document, input => call<Poll>("poll", input), (result, changed, gap) => {
    const { snapshot, sample, identity } = result
    if (changed || snapshot.lines.length) {
      setLogs(previous => [...(changed ? [] : previous), ...snapshot.lines].slice(-3000))
    }
    if (sample) {
      setSamples(previous => appendSample(previous, {
        ...sample, tps: snapshot.tps, mspt: snapshot.mspt,
        identity: sample.server?.identity ?? identity, gap,
      }))
    }
    if (initialPoll.current) {
      initialPoll.current = false
      if (!sessionStorage.getItem("ctsm-window-opened")) {
        sessionStorage.setItem("ctsm-window-opened", "1")
        if (result.preferences?.minimize_on_launch)
          void getCurrentWindow().minimize().catch(error => notify(String(error), true))
      }
    }
    if (result.notices?.length) {
      notify(result.notices.map(item => item.message).join(" "), result.notices.some(item => item.severity === "error"),
        result.notices.some(item => item.severity === "warning"))
    }
    setShot(result)
    setConnection("ok")
  }, error => {
    setConnection("error")
    setConnectionError(String(error))
  }), [notify])

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      clearTimeout(timeout.current)
      clearTimeout(pending.current)
    }
  }, [])

  const snapshot = shot?.snapshot
  const state = connection === "error" ? "erro" : snapshot?.state ?? ""
  const status = connection === "error" ? "Reconectando" : states[state] ?? "Conectando"
  const title = routes.find(([id]) => id === page)?.[1]
  return <MotionConfig reducedMotion={shot?.preferences?.reduce_motion ? "always" : "user"}><div className="grid h-full grid-cols-[3.65rem_minmax(0,1fr)] lg:grid-cols-[13rem_minmax(0,1fr)]">
    <aside className="flex min-h-0 flex-col gap-5 border-r border-border bg-[#141920] p-2 lg:p-3">
      <div className="flex min-h-11 items-center justify-center gap-2 lg:justify-start lg:px-2">
        <Server aria-hidden className="size-5 shrink-0 text-primary" />
        <span className="hidden font-semibold tracking-tight lg:inline">CT Server Manager</span>
      </div>
      <nav aria-label="Navegação principal" className="grid min-h-0 gap-1 overflow-y-auto">
        <LayoutGroup id="navigation">{routes.map(([id, label, Icon]) => <motion.button key={id} type="button"
          whileTap={{ scale: 0.97 }} transition={quick} aria-current={id === page ? "page" : undefined} aria-label={label} title={label}
          onClick={() => { if (id !== page) screen.current?.scrollTo(0, 0); setPage(id) }} className={cn("relative isolate flex min-h-9 items-center justify-center gap-2.5 rounded-md px-2 text-left text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-ring lg:justify-start",
            id === page ? "text-foreground" : "text-muted-foreground hover:bg-secondary hover:text-foreground")}>
          {id === page && <motion.span aria-hidden layoutId="active-navigation" transition={spring} className="absolute inset-0 -z-10 rounded-md border border-[#354568] bg-[#26334b]" />}
          <Icon aria-hidden className={cn("size-4 shrink-0", id === page && "text-primary")} />
          <span className="hidden lg:inline">{label}</span>
        </motion.button>)}</LayoutGroup>
      </nav>
      <div className="mt-auto border-t border-border pt-3"><Status state={state} label={status} compact /></div>
    </aside>
    <main ref={screen} className="min-w-0 overflow-auto">
      <header className="sticky top-0 z-20 flex min-h-16 flex-wrap items-center justify-between gap-2 border-b border-border bg-background px-4 lg:px-7">
        <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">{title}</h1>
        {shot && <span className="max-w-[45%] truncate text-sm text-muted-foreground" title={shot.root}>{shot.name}</span>}
      </header>
      <div className="mx-auto grid max-w-[94rem] gap-4 p-4 lg:p-7">
        {connection === "error" && <div className="notice flex flex-wrap items-center justify-between gap-2">
          <p role="alert" className="text-[#f1a7aa]">{connectionError}</p>
          {!shot && <Button onClick={() => void openProfile().catch(error => notify(String(error), true))}>Selecionar pasta do servidor</Button>}
        </div>}
        <AnimatePresence mode="wait" initial={false}>
        <motion.div key={page} {...panel} className="grid min-w-0 gap-4">
          <Suspense fallback={<div role="status" aria-label="Carregando tela"><Skeleton className="h-40" /></div>}>
            {page === "overview" && <Dashboard {...{ shot, samples, run, busy, state, status }} connected={connection === "ok"} />}
            {page === "hardware" && <Hardware samples={samples} connected={connection === "ok"} telemetryError={shot?.telemetry_error} />}
            {page === "console" && <Console {...{ logs, history, setHistory, run, busy, notify }} />}
            {page === "mods" && <Mods version={snapshot?.version} {...{ run, busy, notify }} />}
            {page === "operations" && <Operations {...{ run, busy, notify }} supported={snapshot?.player_admin} />}
            {page !== "operations" && page !== "overview" && page !== "hardware" && page !== "console" && page !== "mods" &&
              <Admin {...{ page, snapshot, run, busy, notify }} address={shot?.address} />}
          </Suspense>
        </motion.div>
        </AnimatePresence>
      </div>
    </main>
    <AnimatePresence>{notice && <motion.div {...panel} role={notice.error ? "alert" : "status"} className={cn("fixed right-4 bottom-4 z-30 max-w-[min(32rem,80vw)] rounded-lg border border-border bg-secondary px-4 py-3 shadow-lg", notice.error ? "text-[#f1a7aa]" : notice.warning && "text-[#edc188]")}>{notice.message}</motion.div>}</AnimatePresence>
  </div></MotionConfig>
}

export function Status({ state, label, compact }: { state: string; label: string; compact?: boolean }) {
  const colors: Record<string, string> = { online: "text-[#8bd9b1]", erro: "text-[#f1a7aa]", iniciando: "text-[#edc188]",
    desligando: "text-[#edc188]", externo: "text-primary" }
  const color = colors[state] ?? "text-muted-foreground"
  return <span title={label} className={cn("inline-flex min-h-7 items-center gap-2 rounded-md bg-secondary px-2.5 text-xs font-medium", color)}>
    <span aria-hidden className="size-2 rounded-full bg-current" />
    <span className={compact ? "sr-only lg:not-sr-only" : ""}>{label}</span>
  </span>
}
