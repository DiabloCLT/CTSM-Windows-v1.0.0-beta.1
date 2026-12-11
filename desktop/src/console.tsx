import { Select, useOptions } from "./components/ui/options"
import { invoke } from "@tauri-apps/api/core"
import { Download, Send } from "lucide-react"
import { memo, useEffect, useMemo, useRef, useState } from "react"
import { Button } from "./components/ui/button"
import { Toolbar } from "./components/ui/surfaces"
import { cn, type Notify, type Run } from "./lib"

const commands = "help list stop save-all say tell kick ban pardon op deop whitelist tp gamemode chunky spark tick".split(" ")

function level(line: string) {
  if (/\/ERROR\]|Exception|^\s+at /.test(line)) return "ERROR"
  if (line.includes("/WARN]")) return "WARN"
  if (line.includes("/INFO]")) return "INFO"
  return ""
}
const Log = memo(function Log({ line }: { line: string }) {
  const type = level(line)
  return <div className={cn(type === "ERROR" && "text-[#f1a7aa]", type === "WARN" && "text-[#edc188]",
    type === "INFO" && line.includes("]: <") && "text-primary")}>{line || "\u00a0"}</div>
})

export function Console({ logs, history, setHistory, run, busy, notify }: {
  logs: [number, string][]; history: string[]; setHistory: (history: string[]) => void
  run: Run; busy: boolean; notify: Notify
}) {
  const [query, setQuery] = useState("")
  const [filter, setFilter] = useState("")
  const [follow, setFollow] = useState(true)
  const [command, setCommand] = useState("")
  const panel = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const lines = useMemo(() => logs.filter(([, line]) =>
    (!filter || level(line) === filter) && line.toLocaleLowerCase().includes(query.toLocaleLowerCase())
  ), [logs, query, filter])
  const suggestions = useOptions<HTMLInputElement>(commands.filter(value => value.includes(command.toLowerCase()))
    .map(value => ({ value, label: value })), setCommand)
  useEffect(() => {
    if (follow && panel.current) panel.current.scrollTop = panel.current.scrollHeight
  }, [lines, follow])
  async function submit() {
    suggestions.close()
    const value = command.trim().replace(/^\//, "")
    if (!value || !await run("command", { command: value })) return
    setHistory([value, ...history].slice(0, 100))
    setCommand(previous => previous === command ? "" : previous)
    input.current?.focus()
  }
  async function exportLogs() {
    try {
      const exported = await invoke<boolean>("export_console", { text: logs.map(([, line]) => line).join("\n") })
      if (exported) notify("Operação concluída.")
    } catch (error) { notify(String(error), true) }
  }
  return <>
    <Toolbar>
      <input className="input flex-1" type="search" aria-label="Pesquisar no console" placeholder="Pesquisar no console" value={query} onChange={e => setQuery(e.target.value)} />
      <Select aria-label="Nível de log" value={filter} onChange={setFilter} options={[{ value: "", label: "Todos os níveis" }, { value: "INFO", label: "INFO" }, { value: "WARN", label: "WARN" }, { value: "ERROR", label: "ERROR" }]} />
      <label className="flex items-center gap-2 text-sm text-muted-foreground"><input type="checkbox" checked={follow} onChange={e => setFollow(e.target.checked)} />Rolagem automática</label>
      <Button disabled={busy} onClick={() => void exportLogs()}><Download />Exportar</Button>
    </Toolbar>
    <div ref={panel} role="region" tabIndex={0} aria-label="Logs do servidor"
      className="h-[max(16rem,calc(100dvh-15rem))] overflow-auto rounded-xl border border-border bg-[#0e1218] p-4 font-mono text-xs leading-6 whitespace-pre">
      {lines.length ? lines.map(([id, line]) => <Log key={id} line={line} />) :
        <span className="text-muted-foreground">{logs.length ? "Nenhuma linha corresponde aos filtros." : "Aguardando logs do servidor…"}</span>}
    </div>
    <form className="flex flex-wrap gap-2" onSubmit={e => { e.preventDefault(); void submit() }}>
      <input ref={node => { input.current = node; suggestions.anchor.current = node }} className="input min-w-44 flex-1 font-mono" aria-label="Comando do servidor" placeholder="Digite um comando"
        {...suggestions.bindings} aria-autocomplete="list" autoComplete="off" value={command}
        onClick={() => suggestions.show()} onChange={e => { setCommand(e.target.value); suggestions.show() }} />
      {suggestions.popup}
      <Button type="submit" variant="default" disabled={busy || !command.trim()}><Send />Enviar</Button>
      <Select className="max-w-48" aria-label="Histórico de comandos" value=""
        onChange={value => { setCommand(value); input.current?.focus() }}
        options={[{ value: "", label: "Histórico de comandos" }, ...history.map(value => ({ value, label: value }))]} />
    </form>
  </>
}
