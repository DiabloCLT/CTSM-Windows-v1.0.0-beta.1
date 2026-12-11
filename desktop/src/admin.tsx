import { PreferencesForm } from "./operations"
import { Select } from "./components/ui/options"
import { invoke } from "@tauri-apps/api/core"
import { Archive, RefreshCw, Save } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { Button } from "./components/ui/button"
import { Card, Field, Table, Toolbar } from "./components/ui/surfaces"
import { bytes, call, confirm, date, type Notify, type Run, type Snapshot, unknown } from "./lib"

type Props = { snapshot?: Snapshot; address?: string; busy: boolean; run: Run; notify: Notify }

function useLoad<T>(operation: string, key = "") {
  const [value, setValue] = useState<T>()
  const [error, setError] = useState("")
  const [revision, setRevision] = useState(0)
  const refresh = useCallback(() => setRevision(previous => previous + 1), [])
  useEffect(() => {
    let active = true
    setError("")
    void call<T>(operation).then(result => { if (active) setValue(result) }, err => { if (active) setError(String(err)) })
    return () => { active = false }
  }, [operation, key, revision])
  return { value, error, refresh }
}
function LoadState({ value, error }: { value: unknown; error: string }) {
  if (error) return <p className="notice text-[#f1a7aa]" role="alert">{error}</p>
  if (value === undefined) return <p className="notice" role="status">Carregando…</p>
  return null
}
async function pick(notify: Notify, kind: "world_folder" | "world_zip" | "datapack") {
  try {
    return await invoke<string | null>("pick_import", { kind })
  } catch (error) { notify(String(error), true) }
}

const playerActions = {
  kick: "Expulsar", ban: "Banir", pardon: "Remover banimento", op: "Conceder OP",
  deop: "Remover OP", "whitelist add": "Adicionar à lista", "whitelist remove": "Remover da lista",
  tp: "Teletransportar", gamemode: "Modo de jogo", tell: "Mensagem privada",
}
type Inspection = { name: string } & (
  { metrics: { ping?: string; dimension?: string } | null } | { error: string }
)

export function PlayerInspection({ inspection }: { inspection: Inspection }) {
  if ("error" in inspection)
    return <p className="notice" role="alert">{inspection.name} · {inspection.error}</p>
  const { metrics } = inspection
  return <p className="notice" role="status">{inspection.name} · {metrics?.ping == null && !metrics?.dimension
    ? "Sem resposta do Minecraft para ping ou dimensão."
    : `Ping: ${metrics.ping == null ? unknown : `${metrics.ping} ms`} · Dimensão: ${metrics.dimension || unknown}`}</p>
}

export function Players({ snapshot, busy, run }: Props) {
  const [view, setView] = useState<"online" | "access" | "history">("online")
  const [name, setName] = useState("")
  const [action, setAction] = useState("kick")
  const [argument, setArgument] = useState("")
  const [inspecting, setInspecting] = useState(false)
  const [inspection, setInspection] = useState<Inspection>()
  const data = useLoad<{ ops: string[] | null; whitelist: string[] | null; banned: string[] | null; sessions: [string, number, number | null][] }>("players")
  useEffect(() => {
    const timer = setInterval(data.refresh, 5000)
    return () => clearInterval(timer)
  }, [data.refresh])
  const active = snapshot?.players
  const choose = (player: string) => <Button key={player} variant="ghost" className="-ml-2" onClick={() => setName(player)}>{player}</Button>
  const present = (list: string[] | null | undefined, player: string) => list == null ? unknown :
    list.some(item => item.toLowerCase() === player.toLowerCase()) ? "Sim" : "Não"
  const available = snapshot?.player_admin !== false && snapshot?.managed === true && snapshot.state === "online"
  async function submit() {
    if (busy || inspecting || !available || !name.trim()) return
    const needsConfirmation = ["kick", "ban", "pardon", "op", "deop", "whitelist add", "whitelist remove"].includes(action)
    if (needsConfirmation && !await confirm(`${playerActions[action as keyof typeof playerActions]} ${name}?`)) return
    if (await run("player_action", { name, action, argument: ["tell", "tp", "gamemode"].includes(action) ? argument : "", confirmed: needsConfirmation }))
      data.refresh()
  }
  async function inspect() {
    setInspection(undefined)
    setInspecting(true)
    try {
      const metrics = await call<{ ping?: string; dimension?: string } | null>("inspect_player", { name })
      setInspection({ name, metrics })
    } catch (error) {
      setInspection({ name, error: String(error) })
    } finally {
      setInspecting(false)
    }
  }

  return <>
    <div className="flex border-b border-border">
      <button className="tab" aria-pressed={view === "online"} onClick={() => setView("online")}>Conectados</button>
      <button className="tab" aria-pressed={view === "access"} onClick={() => setView("access")}>Acesso</button>
      <button className="tab" aria-pressed={view === "history"} onClick={() => setView("history")}>Sessões</button>
    </div>
    <LoadState {...data} />
    {view === "access" ? <Table headers={["Lista", "Jogadores"]} rows={[
      ["Operadores", data.value?.ops], ["Whitelist", data.value?.whitelist], ["Banidos", data.value?.banned],
    ].map(([label, players]) => [label, Array.isArray(players) ? players.length ?
      <div className="flex flex-wrap gap-2">{players.map(choose)}</div> : "Lista vazia." : unknown])} /> :
    view === "history" ? <Table headers={["Jogador", "Entrada", "Saída", "Tempo de jogo"]} rows={data.value?.sessions.map(([player, start, end]) =>
      [choose(player), date(start), date(end), `${Math.max(0, Math.floor((end ?? Date.now() / 1000) - start))} s`]) ?? []} /> :
      <><p className="text-sm text-muted-foreground">{active ? `${active.length} conectado(s)` : "Lista on-line indisponível."}</p>
        <Table headers={["Jogador", "Operador", "Lista de permissões", "Ping", "Dimensão"]} rows={active?.map(player => {
          const metrics = snapshot?.player_metrics?.[player]
          return [choose(player), present(data.value?.ops, player), present(data.value?.whitelist, player),
            metrics?.ping == null ? unknown : `${metrics.ping} ms`, metrics?.dimension ?? unknown]
        }) ?? []} /></>}
    <Card className="p-4">
      <form className="grid gap-3" onSubmit={e => { e.preventDefault(); void submit() }}>
        <h2 className="heading">Gerenciar jogador</h2>
        {!available && <p className="text-sm text-muted-foreground">Ações exigem Minecraft on-line e um supervisor com suporte à administração.</p>}
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Jogador"><input className="input" required pattern="[A-Za-z0-9_]{1,16}" maxLength={16} value={name} onChange={e => setName(e.target.value)} /></Field>
          <Field label="Ação"><Select aria-label="Ação" value={action} onChange={setAction} options={Object.entries(playerActions).map(([key, title]) => ({ value: key, label: title }))} /></Field>
          <Field label="Destino, modo ou mensagem"><input className="input" disabled={!["tell", "tp", "gamemode"].includes(action)} maxLength={500} value={argument} onChange={e => setArgument(e.target.value)} /></Field>
        </div>
        <Toolbar><Button type="submit" variant="default" disabled={busy || inspecting || !available || !name.trim()}>Executar</Button>
          <Button type="button" disabled={busy || inspecting || !active?.includes(name)} onClick={() => void inspect()}>Consultar ping e dimensão</Button>
          <Button onClick={data.refresh}><RefreshCw />Atualizar</Button></Toolbar>
        {inspecting && <p className="notice" role="status">Aguardando resposta do Minecraft…</p>}
        {inspection?.name === name && <PlayerInspection inspection={inspection} />}
      </form>
    </Card>
  </>
}

function Worlds({ busy, run, notify }: Props) {
  const data = useLoad<{ active: string; worlds: { name: string; size: number; dimensions: string[] }[] }>("worlds")
  const [selected, setSelected] = useState("")
  const [name, setName] = useState("")
  const [dimension, setDimension] = useState("DIM-1")
  const [packs, setPacks] = useState<string[]>([])
  const [packError, setPackError] = useState("")
  const [packRevision, setPackRevision] = useState(0)
  useEffect(() => {
    let active = true
    setPacks([])
    setPackError("")
    if (selected) void call<string[]>("datapacks", { name: selected })
      .then(result => { if (active) setPacks(result) }, error => { if (active) setPackError(String(error)) })
    return () => { active = false }
  }, [selected, packRevision])
  async function apply(operation: string, payload: Record<string, unknown>) {
    if (await run(operation, payload)) { data.refresh(); setPackRevision(value => value + 1) }
  }
  async function importWorld(directory: boolean) {
    const source = await pick(notify, directory ? "world_folder" : "world_zip")
    if (!source) return
    const target = name.trim() || source.split("/").at(-1)?.replace(/\.zip$/i, "")
    if (target && await confirm(`Importar o mundo como ${target}?`)) await apply("world_import", { source, name: target })
  }
  async function addPack() {
    const source = await pick(notify, "datapack")
    if (source) await apply("datapack_add", { name: selected, source })
  }
  return <>
    <LoadState {...data} />
    <Table headers={["Mundo", "Ativo", "Tamanho", "Dimensões"]} rows={data.value?.worlds.map(world => [
      <Button variant={selected === world.name ? "default" : "ghost"} onClick={() => setSelected(world.name)}>{world.name}</Button>,
      world.name === data.value?.active ? "Sim" : "Não", bytes(world.size), world.dimensions.join(", ") || "—",
    ]) ?? []} />
    <Card className="grid gap-3 p-4">
      <h2 className="heading">Criar e importar mundos</h2>
      <Field label="Nome de destino"><input className="input" value={name} onChange={e => setName(e.target.value)} /></Field>
      <Toolbar>
        <Button variant="default" disabled={busy || !name.trim()} onClick={async () => {
          if (await confirm("Usar este nome como mundo ativo na próxima inicialização?")) void apply("world_select", { name: name.trim(), create: true })
        }}>Criar mundo</Button>
        <Button disabled={busy} onClick={() => void importWorld(false)}>Importar ZIP</Button>
        <Button disabled={busy} onClick={() => void importWorld(true)}>Importar pasta</Button>
        <Button onClick={data.refresh}><RefreshCw />Atualizar</Button>
      </Toolbar>
    </Card>
    <Card className="grid gap-3 p-4">
      <h2 className="heading">{selected || "Selecione um mundo"}</h2>
      <Toolbar>
        <Button disabled={busy || !selected} onClick={async () => {
          if (await confirm(`Selecionar ${selected} como mundo ativo?`)) void apply("world_select", { name: selected })
        }}>Tornar ativo</Button>
        <Button disabled={busy || !selected} onClick={() => void run("backup", { world: selected })}><Archive />Backup deste mundo</Button>
        <Select aria-label="Dimensão a redefinir" value={dimension} onChange={setDimension} options={[{ value: "DIM-1", label: "Nether" }, { value: "DIM1", label: "End" }]} />
        <Button variant="destructive" disabled={busy || !selected} onClick={async () => {
          if (await confirm(`Redefinir a dimensão de ${selected}? Será criada uma cópia.`))
            void apply("world_reset", { name: selected, dimension })
        }}>Redefinir dimensão</Button>
      </Toolbar>
      <h3 className="heading">Datapacks</h3>
      {packError && <p role="alert" className="text-[#f1a7aa]">{packError}</p>}
      <Table headers={["Arquivo", "Ações"]} rows={packs.map(pack => [pack,
        <Button variant="destructive" disabled={busy} onClick={async () => {
          if (await confirm(`Remover ${pack} após criar uma cópia?`)) void apply("datapack_remove", { name: selected, pack })
        }}>Remover</Button>,
      ])} />
      <div><Button disabled={busy || !selected} onClick={() => void addPack()}>Adicionar datapack</Button></div>
    </Card>
  </>
}

function Backups({ snapshot, busy, run }: Props) {
  const data = useLoad<{ size: number; files: { name: string; size: number; time: number }[] }>("backups")
  const [file, setFile] = useState("")
  const [name, setName] = useState("")
  const event = snapshot?.events.find(item => /backup/i.test(item))
  useEffect(() => { if (event) data.refresh() }, [event, snapshot?.backup, data.refresh])
  async function create() {
    if (snapshot?.managed && !await confirm("Salvar e desligar o servidor temporariamente para copiar o mundo?")) return
    if (await run("backup", { allow_stop: Boolean(snapshot?.managed) })) data.refresh()
  }
  async function restore() {
    if (!await confirm(`Restaurar ${file} em ${name}? O mundo existente será copiado antes da substituição.`)) return
    if (await run("backup_restore", { file, name })) { data.refresh(); setFile("") }
  }
  return <>
    <p className="notice">O backup manual do mundo ativo pode salvar e desligar o servidor gerenciado temporariamente.</p>
    <Toolbar><Button variant="default" disabled={busy || snapshot?.backup} onClick={() => void create()}><Archive />Criar backup</Button>
      <Button onClick={data.refresh}><RefreshCw />Atualizar</Button></Toolbar>
    <LoadState {...data} />
    {data.value && <p className="text-sm text-muted-foreground">Mundo ativo antes da compressão: {bytes(data.value.size)}</p>}
    {(snapshot?.backup || snapshot?.backup_issue || event) && <p role="status" className="notice">
      {snapshot?.backup ? "Backup em andamento…" : snapshot?.backup_issue ?? event}
    </p>}
    <Table headers={["Arquivo", "Tamanho", "Criado em", "Ações"]} rows={data.value?.files.map(item => [
      item.name, bytes(item.size), date(item.time),
      <Toolbar><Button disabled={busy} onClick={() => void run("backup_verify", { file: item.name })}>Verificar</Button>
        <Button disabled={busy} onClick={() => setFile(item.name)}>Restaurar</Button></Toolbar>,
    ]) ?? []} />
    {file && <Card className="grid gap-3 p-4">
      <h2 className="heading">Restaurar {file}</h2>
      <Field label="Nome do mundo de destino"><input className="input" value={name} onChange={e => setName(e.target.value)} /></Field>
      <Toolbar><Button variant="destructive" disabled={busy || !name.trim()} onClick={() => void restore()}>Restaurar backup</Button>
        <Button onClick={() => setFile("")}>Cancelar</Button></Toolbar>
    </Card>}
  </>
}

type Details = { chunky: boolean; voxy_installed: boolean; voice_installed: boolean; voxy: unknown; udp: boolean | null; voice: Record<string, string>; caches: [string, number][] }
const integrationNames = ["Playit", "Chunky", "VoxyServer", "Simple Voice Chat"]
function Integrations({ snapshot, address, busy, run, notify }: Props) {
  const [tab, setTab] = useState("Playit")
  const [region, setRegion] = useState({ dimension: "minecraft:overworld", shape: "square", x: "0", z: "0", radius: "512" })
  const [voxy, setVoxy] = useState<string>()
  const logs = useRef<HTMLPreElement>(null)
  const details = useLoad<Details>("integrations", String(snapshot?.pid ?? ""))
  const addresses = [...new Set([address, ...(snapshot?.playit_addresses ?? [])].filter(Boolean))]
  const remoteJson = JSON.stringify(details.value?.voxy ?? {}, null, 2)
  useEffect(() => { if (logs.current) logs.current.scrollTop = logs.current.scrollHeight }, [snapshot?.playit_logs, tab])
  const chunky = async (command: string) => {
    if (!["cancel", "confirm"].includes(command) || await confirm(`Executar ${command === "cancel" ? "cancelamento" : "confirmação"} no Chunky?`)) void run("chunky_action", { command })
  }
  async function copy() {
    try { await navigator.clipboard.writeText(addresses.join("\n")); notify("Endereços copiados.") }
    catch (error) { notify(String(error), true) }
  }
  return <>
    <div className="flex flex-wrap border-b border-border">{integrationNames.map(name =>
      <button key={name} className="tab" aria-pressed={tab === name} onClick={() => setTab(name)}>{name}</button>)}</div>
    {tab !== "Playit" && <LoadState {...details} />}
    <Card className="grid gap-3 p-4">
      {tab === "Playit" && <>
        <h2 className="heading">Conexão Playit · {snapshot?.agent ?? unknown}</h2>
        <p className="whitespace-pre-line text-sm text-muted-foreground">{addresses.join("\n") || "Nenhum endereço identificado."}</p>
        {snapshot?.playit_error && <p className="text-[#edc188]">{snapshot.playit_error}</p>}
        <pre ref={logs} className="max-h-80 overflow-auto rounded-md bg-background p-3 text-xs">{snapshot?.playit_logs.length ? snapshot.playit_logs.join("\n") : "Aguardando logs do Playit."}</pre>
        <Toolbar><Button disabled={busy} onClick={() => void run("start_agent")}>Iniciar agente</Button>
          <Button disabled={busy} onClick={() => void run("stop_agent")}>Desligar agente</Button>
          <Button disabled={!addresses.length} onClick={() => void copy()}>Copiar endereços</Button></Toolbar>
      </>}
      {tab === "Chunky" && <>
        <h2 className="heading">Pré-geração de terreno</h2>
        <p className="text-sm text-muted-foreground">{snapshot?.chunky || (details.value?.chunky ? "Aguardando progresso no console." : "Chunky não encontrado.")}</p>
        <div className="grid gap-3 sm:grid-cols-2">
          {([["dimension", "Dimensão"], ["x", "Centro X"], ["z", "Centro Z"], ["radius", "Raio em blocos"]] as const).map(([key, label]) =>
            <Field key={key} label={label}><input className="input" value={region[key]} onChange={e => setRegion({ ...region, [key]: e.target.value })} /></Field>)}
          <Field label="Formato"><Select aria-label="Formato" value={region.shape} onChange={value => setRegion({ ...region, shape: value })} options={[{ value: "square", label: "Quadrado" }, { value: "circle", label: "Círculo" }]} /></Field>
        </div>
        <Toolbar><Button disabled={busy} onClick={() => void run("chunky_configure", region)}>Aplicar seleção</Button>
          <Button variant="default" disabled={busy} onClick={() => void run("chunky_configure", { ...region, start: true })}>Iniciar</Button>
          {([["pause", "Pausar"], ["continue", "Continuar"], ["cancel", "Cancelar tarefa"], ["confirm", "Confirmar no Chunky"]] as const).map(([key, label]) =>
            <Button key={key} disabled={busy} onClick={() => chunky(key)}>{label}</Button>)}
        </Toolbar>
      </>}
      {tab === "VoxyServer" && <>
        <h2 className="heading">Cache de LODs</h2>
        <p className="whitespace-pre-line text-sm text-muted-foreground">{details.value?.voxy_installed ?
          details.value.caches.map(([name, size]) => `${name} · ${bytes(size)}`).join("\n") || unknown : "VoxyServer não encontrado."}</p>
        <Field label="Configuração JSON"><textarea className="input min-h-36 font-mono" value={voxy ?? remoteJson} onChange={e => setVoxy(e.target.value)} /></Field>
        <Toolbar><Button disabled={busy} onClick={async () => {
          if (await run("voxy_save", { raw: voxy ?? remoteJson })) { details.refresh(); setVoxy(undefined) }
        }}>Salvar configurações</Button>
          <Button variant="destructive" disabled={busy} onClick={async () => {
            if (await confirm("Copiar e limpar o cache LOD do mundo ativo?") && await run("voxy_clear")) details.refresh()
          }}>Limpar cache de LODs</Button>
          <Button disabled={busy} onClick={() => void run("command", { command: "voxyserver stats" })}>Consultar no console</Button>
        </Toolbar>
      </>}
      {tab === "Simple Voice Chat" && <>
        <h2 className="heading">Simple Voice Chat</h2>
        {details.value?.voice_installed ? <><p className="text-sm text-muted-foreground">Socket UDP local: {details.value.udp == null ? unknown : details.value.udp ? "Vinculado" : "Não detectado"}</p>
          <dl className="grid gap-2 text-sm">{Object.entries(details.value.voice).map(([key, value]) =>
            <div key={key} className="flex flex-wrap gap-2"><dt className="text-muted-foreground">{key}</dt><dd>{value}</dd></div>)}</dl></> :
          <p className="text-sm text-muted-foreground">Simple Voice Chat não encontrado.</p>}
      </>}
    </Card>
    <div><Button onClick={details.refresh}><RefreshCw />Atualizar integrações</Button></div>
  </>
}

type SettingsForm = {
  playit_local: string
  playit_shared?: string | null
  fields: Record<string, { label: string; value: string }>
  labels: Record<string, string>
  panel: Record<string, string>
  icon?: string
  modes: string[]
  difficulties: string[]
}
const optionLabels: Record<string, string> = {
  true: "Sim", false: "Não", survival: "Sobrevivência", creative: "Criativo", adventure: "Aventura",
  spectator: "Espectador", peaceful: "Pacífico", easy: "Fácil", normal: "Normal", hard: "Difícil", shared: "Compartilhada", isolated: "Isolada por perfil",
}
function Settings({ snapshot, busy, run, notify }: Props) {
  const { value: form, error, refresh } = useLoad<SettingsForm>("settings")
  const [values, setValues] = useState<Record<string, string>>({})
  const [config, setConfig] = useState<Record<string, string>>({})
  const [icon, setIcon] = useState<string>()
  useEffect(() => {
    if (form) {
      setValues(Object.fromEntries(Object.entries(form.fields).map(([key, item]) => [key, item.value])))
      setConfig(form.panel)
    }
  }, [form])
  const motd = (values.motd ?? "").replace(/§./g, "")
  async function saveSettings() {
    if (!form) return
    const baseline = Object.fromEntries(Object.entries(form.fields).map(([key, item]) => [key, item.value]))
    const changes = Object.keys(values).some(key => baseline[key] !== values[key])
    if ((changes || icon) && !await confirm("Gravar as alterações para a próxima inicialização do servidor?")) return
    if (await run("settings_save", { values, baseline, config, icon: icon?.split(",")[1] })) {
      for (const [key, value] of Object.entries(values)) form.fields[key].value = value
      if (icon) form.icon = icon
      setIcon(current => current === icon ? undefined : current)
    }
  }
  async function pickExecutable(key: string) {
    try {
      const path = await invoke<string | null>("pick_executable")
      if (path) setConfig(previous => ({ ...previous, [key]: path }))
    } catch (error) { notify(String(error), true) }
  }
  function selectIcon(file?: File) {
    if (!file) return
    if (file.size > 750_000) { notify("Selecione um PNG de 64 × 64 pixels.", true); return }
    const reader = new FileReader()
    reader.onerror = () => notify("Falha ao ler o ícone.", true)
    reader.onload = () => {
      const uri = String(reader.result)
      const image = new Image()
      image.onload = () => {
        if (image.naturalWidth === 64 && image.naturalHeight === 64) setIcon(uri)
        else notify("Selecione um PNG de 64 × 64 pixels.", true)
      }
      image.onerror = () => notify("Selecione um PNG válido.", true)
      if (uri.startsWith("data:image/png;")) image.src = uri
      else notify("Selecione um PNG válido.", true)
    }
    reader.readAsDataURL(file)
  }
  function selectOptions(options: string[], value: string) {
    return [...new Set([...options, value])].map(value => ({ value, label: optionLabels[value] ?? value }))
  }
  return <>
    <PreferencesForm {...{ busy, run, notify }} />
    <LoadState value={form} error={error} />
    {form && <>
      <Card className="flex flex-wrap items-center gap-4 p-4">
        {(icon || form.icon) && <img src={icon ?? form.icon} alt="" className="size-16 rounded-md" />}
        <div className="min-w-0 flex-1"><h2 className="heading">Prévia multiplayer</h2>
          <p className="break-words whitespace-pre-wrap">{motd}</p>
          <p className="text-sm text-muted-foreground">{snapshot?.players?.length ?? "?"}/{values["max-players"]} · {snapshot?.version ?? unknown}</p></div>
        <Field label="Ícone PNG (64 × 64)"><input type="file" className="input max-w-56" accept="image/png" onChange={e => { selectIcon(e.target.files?.[0]); e.target.value = "" }} /></Field>
      </Card>
      <form className="grid gap-4" onSubmit={e => { e.preventDefault(); void saveSettings() }}>
        <Card className="grid gap-3 p-4"><h2 className="heading">Propriedades do servidor</h2>
          <div className="grid gap-3 md:grid-cols-2">{Object.entries(form.fields).map(([key, item]) => {
            const options = key === "difficulty" ? form.difficulties : key === "gamemode" ? form.modes :
              ["hardcore", "pvp", "online-mode", "white-list"].includes(key) ? ["true", "false"] : undefined
            const value = values[key] ?? item.value
            const change = (next: string) => setValues(previous => ({ ...previous, [key]: next }))
            return <Field key={key} label={item.label}>{options ?
              <Select aria-label={item.label} value={value} onChange={change} options={selectOptions(options, value)} /> :
              key === "motd" ? <textarea className="input" value={value} onChange={e => change(e.target.value)} /> :
              <input className="input" value={value} onChange={e => change(e.target.value)} />}</Field>
          })}</div>
        </Card>
        <Card className="grid gap-3 p-4"><h2 className="heading">Perfil local</h2>
          <div className="grid gap-3 md:grid-cols-2">{Object.entries(form.labels).map(([key, label]) => (
            <div key={key} className="flex min-w-0 items-end gap-2">
              <div className="min-w-0 flex-1">
                <Field label={label}>{["restart", "playit_auto", "playit_scope"].includes(key) ?
                  <Select aria-label={label} value={config[key] ?? ""} onChange={value => setConfig({ ...config, [key]: value })} options={selectOptions(key === "playit_scope" ? ["shared", "isolated"] : ["false", "true"], config[key] ?? "")} /> :
                  <input className="input" value={config[key] ?? ""} onChange={e => setConfig({ ...config, [key]: e.target.value })} />}</Field>
              </div>
              {(key === "java" || key === "playit") && <Button type="button" variant="outline" onClick={() => void pickExecutable(key)} aria-label={`Selecionar ${label}`}>Procurar…</Button>}
            </div>
          ))}</div>
        </Card>
        {form.playit_shared && <p className="break-all text-sm text-muted-foreground">Credencial Playit em {config.playit_scope === "shared" ? form.playit_shared : form.playit_local}</p>}
        <p className="text-sm text-muted-foreground">Propriedades, ícone, Java, JVM e rotação do log do processo entram em vigor na próxima inicialização. Telemetria e políticas de backup são lidas durante a execução.</p>
        <Toolbar><Button type="submit" variant="default" disabled={busy}><Save />Salvar</Button>
          <Button type="button" disabled={busy} onClick={async () => {
            if (await confirm("Restaurar os parâmetros padrão do painel? As preferências, propriedades do Minecraft e agendas são mantidas.") &&
                await run("settings_reset", { confirmed: true })) refresh()
          }}>Restaurar parâmetros</Button></Toolbar>
      </form>
    </>}
  </>
}

export default function Admin({ page, ...props }: Props & { page: string }) {
  switch (page) {
    case "players": return <Players {...props} />
    case "worlds": return <Worlds {...props} />
    case "backups": return <Backups {...props} />
    case "integrations": return <Integrations {...props} />
    case "settings": return <Settings {...props} />
    default: return null
  }
}
