import Markdown, { type Components } from "react-markdown"
import rehypeRaw from "rehype-raw"
import rehypeSanitize from "rehype-sanitize"
import remarkGfm from "remark-gfm"
import { animatedBanner, imageSource, markdownAlignment, markdownSchema } from "./modrinth-markdown"
import { Select } from "./components/ui/options"
import { invoke } from "@tauri-apps/api/core"
import { ArrowLeft, ArrowUpRight, Blocks, Check, ChevronLeft, ChevronRight, Download, Heart, Search } from "lucide-react"
import { AnimatePresence, LayoutGroup, motion, useInView } from "motion/react"
import { memo, useEffect, useId, useMemo, useRef, useState } from "react"
import { cardMotion, panel, spring } from "./animation"
import { Button } from "./components/ui/button"
import { Skeleton } from "./components/ui/surfaces"
import { Dialog } from "./components/ui/dialog"
import { cn, type Notify } from "./lib"
import { featuredArt, modrinth, pageSize, projectPath, searchPath, type Hit, type Project, type ProjectDependencies, type Release, type SearchPage } from "./modrinth-api"

const compact = new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 })
const support = { required: "obrigatório", optional: "opcional", unsupported: "sem suporte", unknown: "indefinido" }
const dependencyTypes: Record<string, string> = { required: "Obrigatória", optional: "Opcional", incompatible: "Incompatível", embedded: "Incluída" }
const versionTypes: Record<string, string> = { release: "Estável", beta: "Beta", alpha: "Alfa" }

type ArtImageProps = {
  src?: string | null; alt?: string; className?: string; width?: number | string; height?: number | string
}

const ArtImage = memo(function ArtImage({ src, ...props }: ArtImageProps) {
  return src ? <VisibleImage key={src} src={src} {...props} /> : null
})

function VisibleImage({ src, alt = "", className, width, height }: ArtImageProps & { src: string }) {
  const frame = useRef<HTMLImageElement>(null)
  const visible = useInView(frame, { initial: false })
  const [failed, setFailed] = useState(false)
  const [size, setSize] = useState<{ width: number; height: number }>()
  if (failed) return null
  // Keep the image box when its source is detached so scrolling does not shift the page.
  return <img ref={frame} alt={alt} src={visible ? src : undefined}
    loading="lazy" decoding="async" referrerPolicy="no-referrer" className={cn("mod-image", className)}
    width={width || size?.width} height={height || size?.height}
    onLoad={event => {
      const { naturalWidth, naturalHeight } = event.currentTarget
      setSize({ width: naturalWidth, height: naturalHeight })
    }} onError={() => setFailed(true)} />
}

export function ModArt({ icon, banner, animation, children }: {
  icon?: string | null; banner?: string | null; animation?: string; children?: React.ReactNode
}) {
  return <div className={cn("mod-art", animation && "mod-art-animated")}>
    <ArtImage src={icon} className="mod-art-echo" />
    <ArtImage src={banner === animation ? undefined : banner} className="mod-art-banner" />
    {animation && <ArtImage src={animation} className="mod-art-banner mod-art-demo" />}
    <div className="mod-icon">
      <Blocks aria-hidden className="size-6 text-primary" />
      <ArtImage src={icon} className="absolute inset-0 size-full bg-secondary object-contain" />
    </div>
    {children}
  </div>
}

function Stats({ hit }: { hit: Hit }) {
  return <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground tabular-nums">
    <span className="inline-flex items-center gap-1.5" title={hit.downloads.toLocaleString("pt-BR")}><Download aria-hidden className="size-3.5" />{compact.format(hit.downloads)} downloads</span>
    <span className="inline-flex items-center gap-1.5" title={hit.follows.toLocaleString("pt-BR")}><Heart aria-hidden className="size-3.5" />{compact.format(hit.follows)} seguidores</span>
  </div>
}

function Compatibility({ hit, target }: { hit: Hit; target: string }) {
  const versions = hit.versions ?? []
  const preview = target && versions.includes(target) ? [target] : versions.slice(-3)
  return <div className="grid gap-1.5 text-xs text-muted-foreground">
    <div className="flex flex-wrap gap-1.5">
      <span className="mod-tag">Fabric</span>
      {preview.map(version => <span key={version} className="mod-tag">{version}</span>)}
      {versions.length > preview.length && <span className="mod-tag" title={versions.join(", ")}>+{versions.length - preview.length} versões</span>}
    </div>
    <p>Cliente {support[hit.client_side] ?? support.unknown} · Servidor {support[hit.server_side] ?? support.unknown}</p>
  </div>
}

const ResultCard = memo(function ResultCard({ hit, installed, index, target, open }: {
  hit: Hit; installed: boolean; index: number; target: string; open: (hit: Hit, versions?: boolean) => void
}) {
  const title = useId()
  return <motion.article {...cardMotion(index)} aria-labelledby={title} className="mod-card group">
    <ModArt icon={hit.icon_url} banner={hit.featured_gallery}>
      {installed && <span className="mod-installed"><Check aria-hidden className="size-3" />Instalado</span>}
    </ModArt>
    <div className="flex flex-1 flex-col gap-3 px-4 pt-9 pb-4">
      <div className="min-w-0">
        <h3 id={title} className="truncate text-lg leading-tight font-semibold tracking-tight" title={hit.title}>
          <button type="button" className="mod-card-link text-left" onClick={() => open(hit)}>{hit.title}</button>
        </h3>
        <p className="truncate text-xs text-muted-foreground">por {hit.author}</p>
      </div>
      <p className="line-clamp-2 min-h-[2lh] break-words text-sm text-muted-foreground" title={hit.description}>{hit.description}</p>
      <Stats hit={hit} />
      <div className="flex flex-wrap gap-x-2 gap-y-1 text-xs capitalize text-primary">
        {(hit.display_categories ?? []).filter(category => category !== "fabric").map(category => <span key={category}>{category}</span>)}
      </div>
      <div className="mt-auto border-t border-border pt-3"><Compatibility hit={hit} target={target} /></div>
      <Button className="relative z-10 w-full" onClick={() => open(hit, true)}><Download />Escolher versão</Button>
    </div>
  </motion.article>
})

export function GallerySkeleton({ label }: { label: string }) {
  return <motion.div {...panel} role="status" aria-label={label} className="mod-grid">
    {Array.from({ length: 6 }, (_, index) => <div key={index} className="mod-card">
      <Skeleton className="h-28 rounded-none" />
      <div className="grid gap-3 px-4 pt-9 pb-4">
        <Skeleton className="absolute top-22 left-4 size-15 rounded-xl border-2 border-card" />
        <Skeleton className="h-6 w-1/2" /><Skeleton className="h-4 w-1/3" /><Skeleton className="h-8" />
        <Skeleton className="h-4 w-3/4" /><Skeleton className="h-8 w-2/3" /><Skeleton className="mt-2 h-9" />
      </div>
    </div>)}
  </motion.div>
}

function ProjectDescription({ body, slug, notify }: { body: string; slug: string; notify: Notify }) {
  const base = `https://modrinth.com/mod/${encodeURIComponent(slug)}`
  const components: Components = {
    img: ({ src, alt, width, height }) => (
      <ArtImage src={typeof src === "string" ? src : undefined} alt={alt} width={width} height={height} />
    ),
    table: ({ children }) => <div className="project-table"><table>{children}</table></div>,
    a: ({ href, children, title }) => <a href={href} title={title} onClick={event => {
      if (!href || href.startsWith("#")) return
      event.preventDefault()
      void invoke("open_web_link", { url: href }).catch(error => notify(String(error), true))
    }}>{children}</a>,
  }
  return <section aria-label="Descrição completa" className="project-description">
    <Markdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeRaw, markdownAlignment, [rehypeSanitize, markdownSchema]]}
      components={components} urlTransform={(url, key) => {
        if (key === "src") return imageSource(url)
        if (key !== "href" || !url) return undefined
        if (url.startsWith("#")) return `#user-content-${url.slice(1)}`
        try {
          const link = new URL(url, base)
          if (["https:", "http:"].includes(link.protocol) && !link.username && !link.password) return link.href
        } catch {
          return undefined
        }
      }}>{body}</Markdown>
  </section>
}

function ProjectDetail({ hit, target, serverVersion, versionsFirst, busy, installed, back, notify, install }: {
  hit: Hit; target: string; serverVersion?: string | null; versionsFirst: boolean; busy: boolean; installed: boolean
  back: () => void; notify: Notify; install: (release: Release, target: string) => void
}) {
  const [project, setProject] = useState<Project>()
  const [releases, setReleases] = useState<Release[]>()
  const [versionError, setVersionError] = useState("")
  const [galleryImage, setGalleryImage] = useState<Project["gallery"][number]>()
  const [dependencies, setDependencies] = useState<ProjectDependencies>()
  const [dependenciesUnavailable, setDependenciesUnavailable] = useState(false)
  const [error, setError] = useState("")
  const [attempt, setAttempt] = useState(0)
  const [chosen, setChosen] = useState("")
  const [section, setSection] = useState<"overview" | "versions">(versionsFirst ? "versions" : "overview")
  const [compatibleOnly, setCompatibleOnly] = useState(Boolean(target))
  const heading = useRef<HTMLHeadingElement>(null)
  const path = projectPath(hit.project_id)

  useEffect(() => { heading.current?.focus() }, [])
  useEffect(() => {
    let active = true
    modrinth<Project>(path).then(details => {
      if (active) setProject(details)
    }, error => { if (active) setError(String(error)) })
    return () => { active = false }
  }, [attempt, path])

  useEffect(() => {
    if (section !== "versions") return
    let active = true
    setVersionError("")
    setDependenciesUnavailable(false)
    const versions = path + "/version?" + new URLSearchParams({ loaders: JSON.stringify(["fabric"]) })
    modrinth<Release[]>(versions).then(options => {
      if (active) setReleases(options)
    }, error => { if (active) setVersionError(String(error)) })
    modrinth<ProjectDependencies>(path + "/dependencies").then(data => {
      if (active) setDependencies(data)
    }, () => { if (active) setDependenciesUnavailable(true) })
    return () => { active = false }
  }, [attempt, path, section])

  const animation = useMemo(() => project && animatedBanner(project), [project])
  const shown = releases?.filter(release => !compatibleOnly || release.game_versions.includes(target))
  const release = shown?.find(version => version.id === chosen) ?? shown?.[0]
  const canInstall = Boolean(release && serverVersion && release.game_versions.includes(serverVersion) && hit.server_side !== "unsupported")

  return <motion.div {...panel} className="min-w-0 space-y-5">
    <Button variant="ghost" onClick={back}><ArrowLeft />Voltar à galeria</Button>
    <div className="mod-card">
      <ModArt icon={hit.icon_url} banner={(project && featuredArt(project)) || hit.featured_gallery} animation={animation}>
        {installed && <span className="mod-installed"><Check aria-hidden className="size-3" />Instalado</span>}
      </ModArt>
      <div className="flex flex-wrap items-start justify-between gap-4 px-5 pt-10 pb-5 sm:px-7">
        <div className="min-w-0 space-y-2">
          <h2 ref={heading} tabIndex={-1} className="break-words text-3xl font-semibold tracking-tight outline-none">{hit.title}</h2>
          <p className="text-sm text-muted-foreground">por {hit.author}</p>
          <Stats hit={hit} />
          <Compatibility hit={hit} target={target} />
        </div>
        <Button asChild>
          <a href={`https://modrinth.com/mod/${encodeURIComponent(hit.project_id)}`} onClick={event => {
            event.preventDefault()
            void invoke("open_modrinth", { project: hit.project_id }).catch(error => notify(String(error), true))
          }}>Projeto oficial <ArrowUpRight /></a>
        </Button>
      </div>
    </div>
    {error ? <div role="alert" className="notice flex flex-wrap items-center justify-between gap-3"><p>{error}</p><Button onClick={() => { setError(""); setAttempt(value => value + 1) }}>Tentar novamente</Button></div> :
      !project ? <div role="status" aria-label="Carregando projeto"><Skeleton className="h-48" /></div> :
      <LayoutGroup id={hit.project_id}>
        <div className="flex gap-1 border-b border-border">
          {(["overview", "versions"] as const).map(value => <button key={value} type="button" className="tab" aria-pressed={section === value} onClick={() => setSection(value)}>
            {section === value && <motion.span className="tab-indicator" layoutId="project-section" />}
            {value === "overview" ? "Sobre o mod" : "Versões e dependências"}
          </button>)}
        </div>
        <AnimatePresence mode="wait" initial={false}>
          {section === "overview" ? <motion.div key="overview" {...panel} className="grid gap-7">
            <ProjectDescription body={project.body || hit.description} slug={project.slug} notify={notify} />
            {Boolean(project.gallery?.length) && <section className="grid gap-3">
              <h3 className="heading">Galeria</h3>
              <div className="mod-grid">{project.gallery.map(image => <figure key={image.url} className="overflow-hidden rounded-xl border border-border bg-card">
                <button type="button" className="block w-full overflow-hidden focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-ring"
                  aria-label={`Ampliar imagem: ${image.title || hit.title}`} onClick={() => setGalleryImage(image)}>
                  <ArtImage src={image.raw_url || image.url} alt="" className="aspect-video w-full object-contain" />
                </button>
                {(image.title || image.description) && <figcaption className="px-3 py-2 text-sm text-muted-foreground">{[image.title, image.description].filter(Boolean).join(" · ")}</figcaption>}
              </figure>)}</div>
            </section>}
          </motion.div> : <motion.section key="versions" {...panel} className="grid gap-4">
            {target && <label className="flex w-fit cursor-pointer items-center gap-2 text-sm text-muted-foreground">
              <input type="checkbox" checked={compatibleOnly} onChange={event => setCompatibleOnly(event.target.checked)} /> Compatíveis com Minecraft {target}
            </label>}
            {versionError ? <div role="alert" className="notice flex flex-wrap items-center justify-between gap-3">
              <p>{versionError}</p><Button onClick={() => setAttempt(value => value + 1)}>Tentar novamente</Button>
            </div> : !releases ? <div role="status" aria-label="Carregando versões"><Skeleton className="h-24" /></div> : release ? <>
              <label className="grid gap-1.5 text-sm text-muted-foreground">Versão Fabric
                <Select aria-label="Versão Fabric" value={release.id} onChange={setChosen} options={shown?.map(item => ({ value: item.id, label: `${item.version_number} · ${versionTypes[item.version_type] ?? item.version_type} · Minecraft ${item.game_versions.join(", ")}` })) ?? []} />
              </label>
              <div className="flex flex-wrap items-center gap-3">
                <Button variant="default" disabled={busy || !canInstall} onClick={() => { if (canInstall && serverVersion) install(release, serverVersion) }}><Download />Instalar no servidor</Button>
                {!canInstall && <p className="text-sm text-muted-foreground">{serverVersion ? `Escolha uma versão compatível com Minecraft ${serverVersion}.` : "Versão do servidor indisponível."}</p>}
              </div>
              <section className="border-t border-border pt-4">
                <h3 className="heading">Dependências de {release.version_number}</h3>
                {release.dependencies.length ? <ul className="mt-2 divide-y divide-border">
                  {release.dependencies.map((dependency, index) => {
                    const requiredVersion = dependencies?.versions.find(item => item.id === dependency.version_id)
                    const projectId = dependency.project_id ?? requiredVersion?.project_id
                    const requiredProject = dependencies?.projects.find(item => item.id === projectId)
                    return <li key={index} className="flex flex-wrap items-baseline justify-between gap-2 py-2.5 text-sm">
                      <span className="break-all">{requiredProject?.title ?? dependency.file_name ?? projectId ?? dependency.version_id}{requiredVersion && ` · ${requiredVersion.version_number}`}</span>
                      <span className="text-xs text-muted-foreground">{dependencyTypes[dependency.dependency_type] ?? dependency.dependency_type}</span>
                    </li>
                  })}
                </ul> : <p className="mt-2 text-sm text-muted-foreground">Esta versão não declara dependências.</p>}
                {release.dependencies.length > 0 && dependenciesUnavailable && <p className="mt-2 text-xs text-muted-foreground">Os nomes das dependências estão temporariamente indisponíveis.</p>}
              </section>
            </> : <p className="notice">Nenhuma versão Fabric encontrada para este filtro.</p>}
          </motion.section>}
        </AnimatePresence>
      </LayoutGroup>}
    <AnimatePresence>{galleryImage && <Dialog wide title={galleryImage.title || hit.title} onClose={() => setGalleryImage(undefined)}>
      <ArtImage src={galleryImage.raw_url || galleryImage.url} alt={galleryImage.description || galleryImage.title || hit.title} className="my-3 max-h-[65vh] w-full object-contain" />
      <Button onClick={() => setGalleryImage(undefined)}>Fechar</Button>
    </Dialog>}</AnimatePresence>
  </motion.div>
}

export const Modrinth = memo(function Modrinth({ version, installed, busy, active, notify, install }: {
  version?: string | null; installed: Set<string>; busy: boolean; active: boolean; notify: Notify; install: (release: Release, target: string) => void
}) {
  const [term, setTerm] = useState("")
  const [minecraft, setMinecraft] = useState<string>()
  const [versionFilter, setVersionFilter] = useState<string>()
  const target = versionFilter ?? version ?? ""
  const [order, setOrder] = useState("relevance")
  const [query, setQuery] = useState("")
  const [page, setPage] = useState(0)
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<{ path: string; data?: SearchPage; error?: string }>()
  const [detail, setDetail] = useState<{ hit: Hit; versions: boolean }>()
  const searchField = useRef<HTMLInputElement>(null)
  const root = useRef<HTMLDivElement>(null)
  const detailsOrigin = useRef<{ id: string; versions: boolean; scroll: number } | undefined>(undefined)
  const path = searchPath(query, target.trim(), order, page * pageSize)

  useEffect(() => {
    if (minecraft === undefined) return
    const timer = setTimeout(() => { setPage(0); setVersionFilter(minecraft.trim()) }, 250)
    return () => clearTimeout(timer)
  }, [minecraft])

  useEffect(() => {
    if (!active) return
    let current = true
    modrinth<SearchPage>(path).then(data => {
      if (current) setResult({ path, data })
    }, error => { if (current) setResult({ path, error: String(error) }) })
    return () => { current = false }
  }, [active, attempt, path])

  const open = useRef((hit: Hit, versions = false) => {
    detailsOrigin.current = { id: hit.project_id, versions, scroll: root.current?.closest("main")?.scrollTop ?? 0 }
    setDetail({ hit, versions })
    root.current?.closest("main")?.scrollTo(0, 0)
  }).current

  const data = result?.data
  const loading = result?.path !== path
  const error = result?.path === path ? result.error : undefined
  const changePage = (next: number) => {
    setPage(next)
    root.current?.scrollIntoView({ block: "start" })
  }

  return <div ref={root} hidden={!active} className="scroll-mt-20">
    {active && <AnimatePresence mode="wait" initial={false}>
      {detail ? <ProjectDetail key={detail.hit.project_id} hit={detail.hit} target={target.trim()} serverVersion={version}
        versionsFirst={detail.versions} installed={installed.has(detail.hit.project_id)} busy={busy} notify={notify} install={install}
        back={() => setDetail(undefined)} /> :
      <motion.div key="gallery" {...panel} className="grid min-w-0 gap-4" onAnimationComplete={() => {
        const saved = detailsOrigin.current
        if (saved) {
          const buttons = root.current?.querySelectorAll<HTMLButtonElement>(`[data-project="${CSS.escape(saved.id)}"] button`)
          const focus = buttons?.[saved.versions ? 1 : 0] ?? searchField.current
          focus?.focus({ preventScroll: true })
          root.current?.closest("main")?.scrollTo(0, saved.scroll)
          detailsOrigin.current = undefined
        }
      }}>
        <header className="market-header">
          <div><h2 className="text-3xl font-semibold tracking-tight">Explorar mods</h2>
            <p className="mt-1 text-sm text-muted-foreground">Projetos Fabric com suporte a servidor, direto do Modrinth.</p></div>
          <span className="mod-tag w-fit">{target ? `Minecraft ${target}` : "Todas as versões"}</span>
        </header>
        <form className="market-toolbar" onSubmit={event => { event.preventDefault(); setPage(0); setQuery(term.trim()); setVersionFilter(minecraft?.trim()) }}>
          <label className="relative min-w-0 flex-1">
            <Search aria-hidden className="pointer-events-none absolute top-2.5 left-3 size-4 text-muted-foreground" />
            <input ref={searchField} className="input w-full !pl-9" aria-label="Pesquisar no Modrinth" placeholder="Nome ou função do mod" value={term} onChange={event => setTerm(event.target.value)} type="search" />
          </label>
          <Button variant="default" type="submit"><Search />Pesquisar</Button>
          <input className="input w-32" aria-label="Versão do Minecraft" placeholder="Minecraft" value={minecraft ?? version ?? ""} onChange={event => setMinecraft(event.target.value)} />
          <Select aria-label="Ordenar projetos" value={order} onChange={value => { setOrder(value); setPage(0) }}
            options={[{ value: "relevance", label: "Relevância" }, { value: "downloads", label: "Mais baixados" }, { value: "follows", label: "Mais seguidos" }, { value: "updated", label: "Atualizados" }, { value: "newest", label: "Mais recentes" }]} />
        </form>
        {loading && data && <span className="sr-only" role="status">Atualizando projetos…</span>}
        <div aria-busy={loading && !error} className={cn("transition-opacity duration-(--ui-fast)", loading && data && "opacity-65")}>
          <AnimatePresence mode="wait" initial={false}>
            {error ? <motion.div {...panel} key="error" role="alert" className="notice flex flex-wrap items-center justify-between gap-3">
              <p>Não foi possível consultar o Modrinth. {error}</p><Button onClick={() => { setResult(undefined); setAttempt(value => value + 1) }}>Tentar novamente</Button>
            </motion.div> : !data ? <GallerySkeleton key="loading" label="Carregando projetos do Modrinth" /> :
              <motion.div {...panel} key="content" className="grid gap-4">
                {data.hits.length ? <>
                  <div className="mod-grid"><AnimatePresence mode="popLayout">
                    {data.hits.map((hit, index) => <motion.div layout="position" transition={{ layout: spring }} exit={{ opacity: 0 }} data-project={hit.project_id} key={hit.project_id} className="grid min-w-0">
                      <ResultCard hit={hit} index={index} installed={installed.has(hit.project_id)} target={target.trim()} open={open} />
                    </motion.div>)}
                  </AnimatePresence></div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
                    <span>{((data.offset ?? page * pageSize) + 1).toLocaleString("pt-BR")}–{((data.offset ?? page * pageSize) + data.hits.length).toLocaleString("pt-BR")} de {data.total_hits.toLocaleString("pt-BR")} projetos</span>
                    <div className="flex gap-2">
                      <Button aria-label="Página anterior" disabled={loading || !page} onClick={() => changePage(page - 1)}><ChevronLeft /></Button>
                      <Button aria-label="Próxima página" disabled={loading || (page + 1) * pageSize >= data.total_hits} onClick={() => changePage(page + 1)}><ChevronRight /></Button>
                    </div>
                  </div>
                </> : <p className="notice">Nenhum projeto encontrado. Ajuste a busca ou a versão do Minecraft.</p>}
              </motion.div>}
          </AnimatePresence>
        </div>
      </motion.div>}
    </AnimatePresence>}
  </div>
})
