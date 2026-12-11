import { invoke } from "@tauri-apps/api/core"
import { useCallback, useEffect, useState } from "react"
import { Button } from "./components/ui/button"
import { Select } from "./components/ui/options"
import { Card, Field, Table, Toolbar } from "./components/ui/surfaces"
import { call, confirm, date, type Notify, type Notice, type Preferences, type Run } from "./lib"

type Props = { busy: boolean; notify: Notify; run: Run }
type Schedule = { id: string; kind: string; hours: number; next: number; paused: boolean; warning: number }
type Profile = { id: string; root: string; selected: boolean; available: boolean; name: string }
type Activity = Notice & { time: number; source: "manual" | "automatic"; detail: string }

const kinds = { backup: "Backup automático", restart: "Reiniciar Minecraft vazio",
  maintenance: "Verificar configuração do servidor", cleanup: "Limpar temporários de backup" }
const channels: Record<string, string> = {
  online: "Minecraft on-line", offline: "Minecraft encerrado", crash: "Falhas inesperadas",
  reconnect: "Reconexão do supervisor", agent_down: "Queda do Playit", backup_done: "Backup concluído",
  backup_deferred: "Backup adiado", backup_error: "Falha no backup", resources: "Uso elevado de recursos",
  critical: "Diagnóstico crítico", schedule_warning: "Aviso de reinicialização", schedule_reminder: "Aviso de outras tarefas",
}
const severity = { info: "Informação", warning: "Aviso", error: "Erro" }

function useQuery<T>(action: string) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState("")
  const [revision, revise] = useState(0)
  const refresh = useCallback(() => revise(value => value + 1), [])
  useEffect(() => {
    let active = true
    setError("")
    void call<T>(action).then(value => { if (active) setData(value) },
      error => { if (active) setError(String(error)) })
    return () => { active = false }
  }, [action, revision])
  return { data, error, refresh }
}

function Load({ data, error }: { data: unknown; error: string }) {
  return error ? <p className="notice text-[#f1a7aa]" role="alert">{error}</p> :
    data === undefined ? <p role="status">Carregando…</p> : null
}

function Schedules({ busy, run, notify }: Props) {
  const result = useQuery<{ tasks: Schedule[]; legacy: { hours: number; next: number | null } | null }>("schedules")
  const prefs = useQuery<Preferences>("preferences")
  const [kind, setKind] = useState<keyof typeof kinds>("backup")
  const [hours, setHours] = useState(24)
  const [warning, setWarning] = useState(5)
  const [first, setFirst] = useState("")
  async function create() {
    const start = new Date(first).getTime()
    if (!Number.isFinite(start)) { notify("Selecione a data e a hora da primeira execução.", true); return }
    const question = kind === "restart" ?
      "Autorizar reinicializações agendadas do servidor gerenciado quando estiver vazio? O Minecraft receberá um aviso prévio." :
      kind === "cleanup" ? "Autorizar a remoção recorrente de arquivos temporários de backup abandonados há mais de 24 horas?" : undefined
    const authorized = question ? await confirm(question) : false
    if (question && !authorized) return
    if (await run("schedule_edit", { operation: "create", kind, hours, warning, first: Math.floor(start / 1000), authorized }))
      result.refresh()
  }
  async function change(row: Schedule, operation: string) {
    if (operation === "cancel" && !await confirm("Cancelar este agendamento recorrente?")) return
    if (await run("schedule_edit", { operation, id: row.id })) result.refresh()
  }
  return <>
    <Load {...result} />
    {prefs.data?.pause_schedules && <p role="status">Execução automática pausada nas preferências.</p>}
    {result.data && <Table headers={["Tarefa", "Próximo horário", "Intervalo", "Ações"]} rows={result.data.tasks.map(row => [
      kinds[row.kind as keyof typeof kinds], row.paused ? "Pausada" : date(row.next), `${row.hours} h`,
      <Toolbar><Button disabled={busy} onClick={() => void change(row, row.paused ? "resume" : "pause")}>{row.paused ? "Retomar" : "Pausar"}</Button>
      <Button disabled={busy} onClick={() => void change(row, "cancel")}>Cancelar</Button></Toolbar>,
    ])} />}
    {result.data?.legacy && <p className="text-sm text-muted-foreground">Backup por intervalo das configurações · a cada {result.data.legacy.hours} h · {result.data.legacy.next ?
      date(result.data.legacy.next) : "aguardando o supervisor calcular o próximo horário"}.</p>}
    <Card className="p-4">
      <form className="grid gap-3" onSubmit={event => { event.preventDefault(); void create() }}>
        <h2 className="heading">Nova tarefa recorrente</h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Tarefa"><Select aria-label="Tarefa" value={kind} onChange={value => setKind(value as keyof typeof kinds)}
            options={Object.entries(kinds).map(([value, label]) => ({ value, label }))} /></Field>
          <Field label="Primeira execução (hora local)"><input required type="datetime-local" className="input" value={first} onChange={e => setFirst(e.target.value)} /></Field>
          <Field label="Repetir a cada (horas)"><input required type="number" min={1} max={720} className="input" value={hours} onChange={e => setHours(e.target.valueAsNumber)} /></Field>
          <Field label="Antecedência do aviso (minutos)"><input required type="number" min={kind === "restart" ? 1 : 0} max={30} className="input" value={warning} onChange={e => setWarning(e.target.valueAsNumber)} /></Field>
        </div>
        <p className="text-sm text-muted-foreground">Os intervalos são fixos. O próximo horário local pode mudar com o fuso ou horário de verão.</p>
        <Toolbar><Button type="submit" variant="default" disabled={busy}>Agendar</Button><Button onClick={result.refresh}>Atualizar</Button></Toolbar>
      </form>
    </Card>
  </>
}

function Profiles({ busy, run, notify }: Props) {
  const result = useQuery<Profile[]>("profiles")
  const [label, setLabel] = useState("")
  const [pending, setPending] = useState(false)
  async function manage(operation: string, id?: string) {
    setPending(true)
    try {
      if (await invoke<boolean>("manage_profile", { operation, id })) {
        if (operation === "export") notify("Configurações exportadas.")
        else window.location.reload()
      } else result.refresh()
    } catch (error) { notify(String(error), true) }
    finally { setPending(false) }
  }
  const disabled = busy || pending
  return <>
    <Load {...result} />
    {pending && <p role="status">Operação de perfil em andamento…</p>}
    {result.data && <Table headers={["Perfil", "Pasta", "Seleção"]} rows={result.data.map(profile => [
      profile.name, <span className="break-all">{profile.root}</span>, profile.selected ? "Selecionado" :
        profile.available ? <Button disabled={disabled} onClick={() => void manage("select", profile.id)}>Selecionar</Button> : "Pasta indisponível",
    ])} />}
    <Toolbar>
      <Button disabled={disabled} onClick={() => void manage("register")}>Cadastrar servidor</Button>
      <Button disabled={disabled} onClick={() => void manage("duplicate")}>Duplicar configurações</Button>
      <Button disabled={disabled} onClick={() => void manage("export")}>Exportar perfil</Button>
      <Button disabled={disabled} onClick={() => void manage("import")}>Importar perfil</Button>
    </Toolbar>
    <p className="text-sm text-muted-foreground">Para cadastrar, importar ou duplicar, selecione uma pasta com server.jar e porta própria. A transferência inclui opções JVM, telemetria e retenção.</p>
    <form className="grid max-w-sm gap-3" onSubmit={async event => {
      event.preventDefault()
      if (await run("profile_rename", { name: label })) { setLabel(""); result.refresh() }
    }}>
      <Field label="Novo nome do perfil selecionado"><input className="input" required maxLength={64} value={label} onChange={e => setLabel(e.target.value)} /></Field>
      <div><Button type="submit" disabled={disabled}>Renomear</Button></div>
    </form>
  </>
}

export function PreferencesForm({ busy, run }: Props) {
  const result = useQuery<Preferences>("preferences")
  const [draft, setDraft] = useState<Preferences>()
  useEffect(() => { setDraft(result.data) }, [result.data])
  return <>
    <Load {...result} />
    {draft && <Card className="p-4">
      <form className="grid gap-4" onSubmit={async event => {
        event.preventDefault()
        if (await run("preferences_save", { values: draft })) result.refresh()
      }}>
        <h2 className="heading">Preferências do painel</h2>
        <Field label="Exibir notificações em"><Select aria-label="Exibir notificações em" value={draft.delivery}
          options={[{ value: "native", label: "Sistema, com fallback no painel" }, { value: "interface", label: "Painel" }]}
          onChange={value => setDraft({ ...draft, delivery: value as Preferences["delivery"] })} /></Field>
        <fieldset className="grid gap-2 sm:grid-cols-2">
          <legend className="mb-2 text-sm text-muted-foreground">Eventos a notificar</legend>
          {Object.entries(channels).map(([key, label]) =>
            <label key={key} className="flex items-center gap-2"><input type="checkbox" checked={draft.notifications.includes(key)}
              onChange={event => setDraft({ ...draft, notifications: event.target.checked ?
                [...draft.notifications, key] : draft.notifications.filter(item => item !== key) })} />{label}</label>)}
        </fieldset>
        <Field label="Limite do histórico administrativo"><input type="number" className="input" required min={25} max={5000} value={draft.history_limit}
          onChange={event => setDraft({ ...draft, history_limit: event.target.valueAsNumber })} /></Field>
        <div className="grid gap-2">
          <label className="flex items-center gap-2"><input type="checkbox" checked={draft.pause_schedules}
            onChange={event => setDraft({ ...draft, pause_schedules: event.target.checked })} />Pausar tarefas automáticas</label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={draft.reduce_motion}
            onChange={event => setDraft({ ...draft, reduce_motion: event.target.checked })} />Reduzir movimento no painel</label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={draft.minimize_on_launch}
            onChange={event => setDraft({ ...draft, minimize_on_launch: event.target.checked })} />Minimizar na próxima abertura</label>
        </div>
        <Toolbar><Button type="submit" variant="default" disabled={busy}>Salvar preferências</Button>
          <Button disabled={busy} onClick={async () => {
            if (await confirm("Restaurar as preferências padrão do painel?") &&
                await run("preferences_reset", { confirmed: true })) result.refresh()
          }}>Restaurar preferências</Button></Toolbar>
      </form>
    </Card>}
  </>
}

function History() {
  const result = useQuery<Activity[]>("activity")
  return <>
    <Toolbar><Button onClick={result.refresh}>Atualizar histórico</Button></Toolbar>
    <Load {...result} />
    {result.data && <Table headers={["Horário", "Origem", "Nível", "Atividade"]} rows={result.data.map(row => [
      date(row.time), row.source === "manual" ? "Manual" : "Automática", severity[row.severity],
      <span>{row.message}{row.detail && <small className="block text-muted-foreground">{row.detail}</small>}</span>,
    ])} />}
  </>
}

export default function Operations({ supported, ...props }: Props & { supported?: boolean }) {
  const [view, setView] = useState("Agenda")
  return <>
    <nav className="flex flex-wrap border-b border-border" aria-label="Operações">
      {["Agenda", "Perfis", "Histórico"].map(tab => <button key={tab} className="tab" type="button"
        aria-pressed={view === tab} onClick={() => setView(tab)}>{tab}</button>)}
    </nav>
    {view === "Agenda" && (supported ? <Schedules {...props} /> :
      <p className="notice">Agenda avançada indisponível até conectar um supervisor com suporte à Etapa 5.</p>)}
    {view === "Perfis" && <Profiles {...props} />}
    {view === "Histórico" && <History />}
  </>
}
