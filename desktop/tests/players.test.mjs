import assert from "node:assert/strict"
import { test } from "node:test"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { createServer } from "vite"

test("Jogadores aceita snapshots legados e apresenta a resposta da consulta", async () => {
  const vite = await createServer({
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, ws: false, hmr: false, watch: null },
  })
  try {
    const { Players, PlayerInspection } = await vite.ssrLoadModule("/src/admin.tsx")
    const props = { busy: false, run: async () => true, notify: () => {} }
    const legacy = { managed: true, state: "online", players: ["Tester"] }
    const render = snapshot => renderToStaticMarkup(createElement(Players, { ...props, snapshot }))
    const warning = /Ações exigem Minecraft on-line/
    assert.doesNotMatch(render(legacy), warning)
    assert.match(render({ ...legacy, player_admin: false }), warning)
    assert.match(render({ ...legacy, managed: false }), warning)
    assert.match(render({ ...legacy, state: "offline" }), warning)
    assert.match(render(legacy), /<button type="button"[^>]*>Consultar ping e dimensão<\/button>/)

    const inspection = data => renderToStaticMarkup(createElement(PlayerInspection, {
      inspection: { name: "Tester", ...data },
    }))
    assert.match(inspection({ metrics: { ping: "0", dimension: "minecraft:overworld" } }),
      /Tester · Ping: 0 ms · Dimensão: minecraft:overworld/)
    assert.match(inspection({ metrics: { dimension: "minecraft:the_nether" } }),
      /Ping: Indisponível · Dimensão: minecraft:the_nether/)
    assert.match(inspection({ metrics: {} }), /Sem resposta do Minecraft/)
    assert.match(inspection({ error: "Backup em andamento." }), /role="alert">Tester · Backup em andamento/)
  } finally {
    await vite.close()
  }
})
