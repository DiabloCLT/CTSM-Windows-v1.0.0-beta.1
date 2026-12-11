import { DisclosureArrow, Select } from "./components/ui/options"
import { Check, ChevronLeft, ChevronRight, Download, LoaderCircle, RefreshCw, Search } from "lucide-react"
import { AnimatePresence, LayoutGroup, motion, useReducedMotion } from "motion/react"
import { memo, useCallback, useEffect, useId, useMemo, useState } from "react"
import { Button } from "./components/ui/button"
import { Toolbar } from "./components/ui/surfaces"
import { bytes, call, confirm, cn, type Notify, type Run, unknown } from "./lib"

import { cardMotion, dropdownSpring, panel, quick, spring } from "./animation"
import { Dialog } from "./components/ui/dialog"
import { GallerySkeleton, ModArt, Modrinth } from "./modrinth"
import { featuredArt, modrinth, pageSize, projectPath, type Project, type Release } from "./modrinth-api"

type Mod = {
  file: string; id?: string; name?: string; description?: string; version?: string
  authors?: (string | { name: string })[]; enabled: boolean; size: number; environment?: string
  missing: string[]; incompatible: string[]; conflicts: string[]; duplicate: boolean
  error?: string; warnings?: string[]; fabric?: boolean; hard_conflicts?: string[]; soft_conflicts?: string[]; depends?: Record<string, unknown>
}
type Artwork = { name?: string; description?: string; version?: string; icon?: string; banner?: string; project?: string }
const authors = (mod: Mod) => Array.isArray(mod.authors) ? mod.authors.map(author => typeof author === "string" ? author : author?.name).filter(Boolean).join(", ") : ""

function ModCard({ mod, art, busy, pending, index, onToggle, onRemove, onUpdate }: {
  mod: Mod; art?: Artwork; busy: boolean; pending?: string; index: number; onToggle: () => void; onRemove: () => void; onUpdate: () => void
}) {
  const [expanded, setExpanded] = useState(false)
  const detailsId = useId()
  const reduce = useReducedMotion()
  const collapsed = { height: 0, opacity: 0, y: reduce ? 0 : -3, scale: reduce ? 1 : 0.99 }
  const name = mod.name || art?.name || mod.id || mod.file
  const diagnostics = [
    mod.error, mod.fabric === false && !mod.error && "Sem metadados Fabric declarados.",
    ...(mod.warnings ?? []), mod.duplicate && "Identificador duplicado",
    mod.missing.length > 0 && `Dependências ausentes: ${mod.missing.join(", ")}`,
    mod.incompatible.length > 0 && `Versões incompatíveis: ${mod.incompatible.join(", ")}`,
    !!mod.hard_conflicts?.length && `Incompatibilidades declaradas: ${mod.hard_conflicts.join(", ")}`,
    !!mod.soft_conflicts?.length && `Avisos de conflito: ${mod.soft_conflicts.join(", ")}`,
    !mod.hard_conflicts && mod.conflicts.length > 0 && `Conflitos ou restrições declaradas: ${mod.conflicts.join(", ")}`,
  ].filter(Boolean)
  return <motion.article {...cardMotion(index)} className="mod-card group" aria-busy={Boolean(pending)}>
    <ModArt icon={art?.icon} banner={art?.banner}>
      <span className={cn("mod-installed", !mod.enabled && "text-muted-foreground")}>
        {pending ? <><LoaderCircle aria-hidden className="size-3.5 motion-safe:animate-spin" />{pending}</> : mod.enabled ? "Ativo" : "Desativado"}
      </span>
    </ModArt>
    <div className="flex flex-1 flex-col gap-3 px-4 pt-9 pb-4">
      <div className="min-w-0">
        <h3 className="truncate text-lg leading-tight font-semibold tracking-tight" title={name}>{name}</h3>
        <p className="truncate text-xs text-muted-foreground" title={authors(mod)}>{authors(mod) || "Autor indisponível"}</p>
      </div>
      <p className="line-clamp-3 min-h-[3lh] break-words text-sm text-muted-foreground" title={mod.description || art?.description}>{mod.description || art?.description || "Descrição indisponível."}</p>
      <div className="flex flex-wrap items-baseline justify-between gap-1 text-xs text-muted-foreground">
        <span className="min-w-0 break-all">Versão {mod.version || art?.version || "indisponível"}</span><span>{bytes(mod.size)}</span>
      </div>
      <div className="text-xs text-muted-foreground">
        <button type="button" className="inline-flex items-center gap-1.5 py-1 text-foreground" aria-expanded={expanded} aria-controls={detailsId} onClick={() => setExpanded(value => !value)}>
          <DisclosureArrow open={expanded} />Detalhes{diagnostics.length ? " · Diagnóstico" : ""}
        </button>
        <div id={detailsId} aria-hidden={!expanded}>
          <AnimatePresence initial={false}>{expanded && <motion.div className="origin-top overflow-hidden"
            initial={collapsed} animate={{ height: "auto", opacity: 1, y: 0, scale: 1 }}
            exit={{ ...collapsed, height: reduce ? "auto" : 0, transition: quick }}
            transition={{ ...dropdownSpring, opacity: quick, height: reduce ? { duration: 0 } : dropdownSpring }}>
            <p className="mt-1 break-all font-mono">{mod.file}</p>
            <p className="mt-1">{({ "*": "Cliente e servidor", client: "Cliente", server: "Servidor" } as Record<string, string>)[mod.environment ?? ""] ?? unknown}</p>
            {mod.depends && Object.keys(mod.depends).length > 0 && <p className="mt-1 break-words">Dependências: {Object.entries(mod.depends).map(([key, value]) => `${key} (${String(value)})`).join(", ")}</p>}
            {diagnostics.map((line, i) => <p key={i} className="mt-1 break-words text-[#edc188]">{line}</p>)}
            {art?.project && <p className="mt-1"><Check aria-hidden className="mr-1 inline size-3" />Projeto Modrinth verificado pelo hash</p>}
          </motion.div>}</AnimatePresence>
        </div>
      </div>
      <div className="mt-auto flex flex-wrap gap-2 border-t border-border pt-3">
        <Button disabled={busy} onClick={onToggle}>{mod.enabled ? "Desativar" : "Ativar"}</Button>
        <Button disabled={busy} onClick={onUpdate} title="Verificar atualização">Atualizar</Button>
        <Button disabled={busy} variant="destructive" onClick={onRemove}>Remover</Button>
      </div>
    </div>
  </motion.article>
}

export default memo(function Mods({ version, run, busy, notify }: { version?: string | null; run: Run; busy: boolean; notify: Notify }) {
  const [tab, setTab] = useState<"local" | "remote">("local")
  const [rows, setRows] = useState<Mod[]>()
  const [artwork, setArtwork] = useState<Record<string, Artwork>>({})
  const [identity, setIdentity] = useState<Record<string, string | null>>({})
  const [loadError, setLoadError] = useState("")
  const [revision, setRevision] = useState(0)
  const [query, setQuery] = useState("")
  const [filter, setFilter] = useState("all")
  const [order, setOrder] = useState("name")
  const [page, setPage] = useState(0)
  const [fetching, setFetching] = useState(false)
  const [pending, setPending] = useState<{ file: string; label: string }>()
  const [selection, setSelection] = useState<{ option: Release; target: string; file?: string }>()
  const [inventoryLoading, setInventoryLoading] = useState(true)

  useEffect(() => {
    let active = true
    setLoadError("")
    setInventoryLoading(true)
    void call<Mod[]>("inventory", { version }).then(data => {
      if (active) {
        setRows(data)
        setArtwork({})
        setIdentity({})
      }
    }, error => { if (active) setLoadError(String(error)) }).finally(() => { if (active) setInventoryLoading(false) })
    return () => { active = false }
  }, [revision, version])

  const filtered = useMemo(() => {
    const search = query.trim().toLocaleLowerCase()
    return (rows ?? []).filter(mod => {
      const status = filter === "all" || mod.enabled === (filter === "enabled")
      return status && [mod.name, mod.id, mod.file, mod.description, authors(mod)].some(value => value?.toLocaleLowerCase().includes(search))
    }).sort((a, b) => order === "size" ? b.size - a.size :
      (a.name || a.file).localeCompare(b.name || b.file, "pt-BR") * (order === "reverse" ? -1 : 1))
  }, [rows, query, filter, order])
  const currentPage = Math.min(page, Math.max(0, Math.ceil(filtered.length / pageSize) - 1))
  const visible = useMemo(() => filtered.slice(currentPage * pageSize, (currentPage + 1) * pageSize), [filtered, currentPage])
  useEffect(() => {
    if (!rows) return
    let active = true
    const priority = new Set(visible.map(mod => mod.file))
    const queue = [
      ...visible.filter(mod => !(mod.file in artwork)),
      ...rows.filter(mod => !priority.has(mod.file) && !(mod.file in identity)),
    ]
    async function fetchArtwork() {
      while (active && queue.length) {
        const { file } = queue.shift()!
        let result: Artwork
        try { result = await call<Artwork>("mod_artwork", { file }) } catch { result = {} }
        if (!active) return
        setIdentity(previous => ({ ...previous, [file]: result.project ?? null }))
        if (priority.has(file)) setArtwork(previous => ({
          ...Object.fromEntries(Object.entries(previous).slice(-(pageSize * 2 - 1))),
          [file]: { ...result, banner: undefined },
        }))
      }
    }
    void fetchArtwork()
    void fetchArtwork()
    return () => { active = false }
    // A new inventory or page reprioritizes the pending artwork lookups.
  }, [visible, rows])

  const [featured, setFeatured] = useState<Record<string, string | undefined>>({})
  useEffect(() => {
    if (tab !== "local") return
    let active = true
    for (const { file } of visible) {
      const project = artwork[file]?.project
      if (project && !(project in featured)) {
        void modrinth<Project>(projectPath(project)).then(data => {
          if (active) setFeatured(previous => ({ ...previous, [project]: featuredArt(data) }))
        }, () => {
          if (active) setFeatured(previous => ({ ...previous, [project]: undefined }))
        })
      }
    }
    return () => { active = false }
  }, [tab, visible, artwork, featured])

  const installed = useMemo(() => new Set(Object.values(identity).filter(project => project !== null)), [identity])
  const selectRemote = useCallback((option: Release, target: string) => setSelection({ option, target }), [])

  async function manage(mod: Mod, remove = false) {
    if (!await confirm(`${remove ? "Remover" : mod.enabled ? "Desativar" : "Ativar"} ${mod.file}? Uma cópia será criada.`)) return
    setPending({ file: mod.file, label: remove ? "Removendo…" : mod.enabled ? "Desativando…" : "Ativando…" })
    if (await run(remove ? "mod_remove" : "mod_toggle", { file: mod.file })) setRevision(value => value + 1)
    setPending(undefined)
  }

  async function getUpdate(file: string) {
    if (!version) { notify("Versão do servidor indisponível.", true); return }
    setFetching(true)
    setPending({ file, label: "Verificando…" })
    try {
      const option = await call<Release | null>("mod_update", { file, version })
      if (option) setSelection({ option, target: version, file })
      else notify("Nenhuma atualização compatível encontrada.")
    } catch (error) { notify(String(error), true) }
    finally { setFetching(false); setPending(undefined) }
  }

  async function install() {
    if (!selection) return
    if (selection.target !== version) { notify("A versão escolhida deve corresponder à versão detectada do servidor.", true); return }
    const { option, target, file } = selection
    if (file) setPending({ file, label: "Atualizando…" })
    if (await run("mod_install", { id: option.id, version: target, file })) {
      setSelection(undefined)
      setRevision(value => value + 1)
    }
    setPending(undefined)
  }

  return <>
    <LayoutGroup id="mods">
      <div className="flex items-center gap-1 border-b border-border">
        {(["local", "remote"] as const).map(value => <button key={value} type="button" className="tab" aria-pressed={tab === value} onClick={() => setTab(value)}>
          {tab === value && <motion.span className="tab-indicator" layoutId="mods-tab" />}
          {value === "local" ? "Instalados" : "Modrinth"}
        </button>)}
      </div>
    </LayoutGroup>
    <AnimatePresence>{selection && <Dialog title={selection.file ? "Atualizar mod" : "Instalar mod"} onClose={() => { if (!busy) setSelection(undefined) }}>
      <p className="my-3 text-sm text-muted-foreground">{selection.option.name || selection.option.version_number} · Minecraft {selection.target}</p>
      <p className="mb-5 text-sm text-muted-foreground">Dependências obrigatórias declaradas no Modrinth: {selection.option.dependencies.filter(item => item.dependency_type === "required").length}.</p>
      <div className="flex flex-wrap justify-end gap-2">
        <Button disabled={busy} onClick={() => setSelection(undefined)}>Cancelar</Button>
        <Button variant="default" disabled={busy} onClick={() => void install()}>
          {busy ? <LoaderCircle className="motion-safe:animate-spin" /> : <Download />}
          {busy ? selection.file ? "Atualizando…" : "Instalando…" : selection.file ? "Atualizar" : "Instalar"}
        </Button>
      </div>
    </Dialog>}</AnimatePresence>
    {tab === "local" && <motion.div {...panel} className="grid gap-4">
      <Toolbar>
        <label className="relative min-w-36 flex-1">
          <Search aria-hidden className="pointer-events-none absolute top-2.5 left-3 size-4 text-muted-foreground" />
          <input className="input w-full !pl-9" type="search" aria-label="Pesquisar mods instalados" placeholder="Pesquisar mods instalados" value={query} onChange={e => { setQuery(e.target.value); setPage(0) }} />
        </label>
        <Select aria-label="Filtrar por status" value={filter} onChange={value => { setFilter(value); setPage(0) }}
            options={[{ value: "all", label: "Todos os status" }, { value: "enabled", label: "Ativos" }, { value: "disabled", label: "Desativados" }]} />
        <Select aria-label="Ordenar por" value={order} onChange={value => { setOrder(value); setPage(0) }}
            options={[{ value: "name", label: "Nome A–Z" }, { value: "reverse", label: "Nome Z–A" }, { value: "size", label: "Maior tamanho" }]} />
        <Button disabled={busy} onClick={() => setRevision(value => value + 1)}><RefreshCw />Atualizar lista</Button>
      </Toolbar>
      <AnimatePresence mode="wait" initial={false}>
      {loadError ? <motion.p {...panel} key="error" role="alert" className="notice text-[#f1a7aa]">{loadError}</motion.p> : !rows ?
        <GallerySkeleton key="loading" label="Carregando mods instalados" /> :
        <motion.div {...panel} key="inventory" className="grid gap-4" aria-busy={inventoryLoading}>
          <div className="mod-grid">
            <AnimatePresence mode="popLayout">
              {visible.map((mod, index) => <motion.div layout="position" transition={{ layout: spring }} exit={{ opacity: 0 }} key={mod.file} className="grid min-w-0">
                <ModCard mod={mod} index={index} art={artwork[mod.file] && { ...artwork[mod.file], banner: featured[artwork[mod.file].project ?? ""] }}
                  pending={pending?.file === mod.file ? pending.label : undefined} busy={busy || fetching || inventoryLoading}
                  onToggle={() => void manage(mod)} onRemove={() => void manage(mod, true)} onUpdate={() => void getUpdate(mod.file)} />
              </motion.div>)}
            </AnimatePresence>
          </div>
          {filtered.length ? 
          <div className="flex items-center justify-between text-sm text-muted-foreground">
            <span>{currentPage * pageSize + 1}–{Math.min((currentPage + 1) * pageSize, filtered.length)} de {filtered.length}</span>
            <Toolbar><Button aria-label="Página anterior" disabled={!currentPage} onClick={() => setPage(currentPage - 1)}><ChevronLeft /></Button>
              <Button aria-label="Próxima página" disabled={(currentPage + 1) * pageSize >= filtered.length} onClick={() => setPage(currentPage + 1)}><ChevronRight /></Button></Toolbar>
          </div>
          : <p className="notice">{rows.length ? "Nenhum mod corresponde aos filtros." : "Nenhum mod instalado."}</p>}
        </motion.div>}
      </AnimatePresence>
    </motion.div>}
    <Modrinth active={tab === "remote"} {...{ version, installed, busy, notify }} install={selectRemote} />
  </>
})
