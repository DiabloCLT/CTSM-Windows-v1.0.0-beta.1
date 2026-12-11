type Environment = "required" | "optional" | "unsupported" | "unknown"

export type Hit = {
  project_id: string; slug: string; title: string; description: string; author: string
  icon_url: string | null; featured_gallery: string | null; downloads: number; follows: number
  display_categories: string[]; versions: string[]; client_side: Environment; server_side: Environment
}

export type Project = {
  id: string; slug: string; title: string; body: string
  gallery: { url: string; raw_url?: string; title: string | null; description: string | null; featured: boolean }[]
}

export type Release = {
  id: string; project_id: string; name: string; version_number: string; version_type: string
  loaders: string[]; game_versions: string[]
  dependencies: { dependency_type: string; project_id: string | null; version_id: string | null; file_name: string | null }[]
}

export type SearchPage = { hits: Hit[]; total_hits: number; offset: number }
export type ProjectDependencies = { projects: Project[]; versions: Release[] }
export const pageSize = 12

const cache = new Map<string, { expires: number; request: Promise<unknown> }>()

export function modrinth<T>(path: string): Promise<T> {
  const entry = cache.get(path)
  if (entry && entry.expires > Date.now()) return entry.request as Promise<T>
  const pending = { expires: Infinity, request: fetch(`https://api.modrinth.com/v2${path}`, {
    credentials: "omit", signal: AbortSignal.timeout(12000),
  }).then(response => {
    if (!response.ok) throw new Error(`Modrinth retornou HTTP ${response.status}.`)
    return response.json() as Promise<T>
  }).then(data => {
    pending.expires = Date.now() + 5 * 60_000
    return data
  }).catch(error => {
    if (cache.get(path) === pending) cache.delete(path)
    throw error
  }) }
  cache.set(path, pending)
  if (cache.size > 100) cache.delete(cache.keys().next().value!)
  return pending.request
}

export const projectPath = (id: string) => `/project/${encodeURIComponent(id)}`
export function featuredArt(project: Project) {
  const featured = project.gallery?.find(image => image.featured)
  return featured?.raw_url || featured?.url
}

export function searchPath(term: string, version: string, order: string, offset: number) {
  const facets = [["project_type:mod"], ["categories:fabric"], ["server_side:required", "server_side:optional"]]
  if (version) facets.push([`versions:${version}`])
  return "/search?" + new URLSearchParams({
    query: term.trim(), facets: JSON.stringify(facets), index: order, limit: String(pageSize), offset: String(offset),
  })
}
