import assert from "node:assert/strict"
import { test } from "node:test"
import { featuredArt, modrinth, projectPath, searchPath } from "../src/modrinth-api.ts"

test("search keeps Fabric and server support filters and forwards pagination", () => {
  const params = new URL(searchPath(" mapa & biomas ", "1.21.1", "downloads", 12), "https://api.modrinth.com").searchParams
  assert.equal(params.get("query"), "mapa & biomas")
  assert.equal(params.get("index"), "downloads")
  assert.equal(params.get("offset"), "12")
  assert.equal(params.get("limit"), "12")
  assert.deepEqual(JSON.parse(params.get("facets")), [
    ["project_type:mod"], ["categories:fabric"], ["server_side:required", "server_side:optional"], ["versions:1.21.1"],
  ])
  assert.equal(searchPath("", "", "relevance", 0).includes("versions"), false)
  assert.equal(projectPath("with/slash"), "/project/with%2Fslash")
})

test("installed artwork uses only an explicitly featured image", () => {
  assert.equal(featuredArt({ gallery: [{ url: "preview", featured: false }] }), undefined)
  assert.equal(featuredArt({ gallery: [{ url: "preview", featured: false }, { url: "banner", featured: true }] }), "banner")
  assert.equal(featuredArt({ gallery: [{ url: "preview.webp", raw_url: "original.gif", featured: true }] }), "original.gif")
})

test("concurrent requests share a promise, successful results are reused, and failed requests retry", async context => {
  let requests = 0
  const fetch = context.mock.method(globalThis, "fetch", async (_url, options) => {
    assert.equal(options.credentials, "omit")
    return ++requests === 1
      ? new Response(null, { status: 503 }) : Response.json({ hits: [], offset: 0, total_hits: 0 })
  })
  const first = modrinth("/search?query=cache-test")
  assert.equal(modrinth("/search?query=cache-test"), first)
  await assert.rejects(first, /HTTP 503/)
  const retry = modrinth("/search?query=cache-test")
  assert.deepEqual(await retry, { hits: [], offset: 0, total_hits: 0 })
  assert.equal(modrinth("/search?query=cache-test"), retry)
  assert.equal(fetch.mock.callCount(), 2)
})
