import assert from "node:assert/strict"
import { test } from "node:test"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import Markdown from "react-markdown"
import rehypeRaw from "rehype-raw"
import rehypeSanitize from "rehype-sanitize"
import remarkGfm from "remark-gfm"
import { animatedBanner, imageSource, markdownAlignment, markdownSchema } from "../src/modrinth-markdown.ts"

const zoomDemo = "https://raw.githubusercontent.com/isXander/Zoomify/1.19/screenshots/zoom-example.gif"
const scrollDemo = "https://raw.githubusercontent.com/isXander/Zoomify/1.19/screenshots/scroll-zoom-example.gif"
const badge = "https://img.shields.io/badge/environment-client-blue"
const zoomify = {
  gallery: [{ url: "https://cdn.modrinth.com/zoomify.webp", featured: true }],
  body: `<p style="text-align: center"><img src="${badge}" alt="Environment"></p>

# Zoomify

![Zoom Example](${zoomDemo})

![Scroll Zoom Example](${scrollDemo})`,
}

test("Zoomify uses its first official demo when the featured image is static", () => {
  assert.equal(animatedBanner(zoomify), zoomDemo)
  const featured = { url: "https://cdn.modrinth.com/preview.webp", raw_url: scrollDemo, featured: true }
  assert.equal(animatedBanner({ ...zoomify, gallery: [featured] }), scrollDemo)
  assert.equal(animatedBanner({ ...zoomify, body: `[Download](${zoomDemo})\n\n\`![code](${zoomDemo})\`` }), undefined)
})

test("renders the Zoomify GIF references, badge and GFM while dropping unsafe HTML", () => {
  const html = renderToStaticMarkup(createElement(Markdown, {
    remarkPlugins: [remarkGfm],
    rehypePlugins: [rehypeRaw, markdownAlignment, [rehypeSanitize, markdownSchema]],
    urlTransform: (url, key) => key === "src" ? imageSource(url) : url,
  }, zoomify.body + `

| Key | Action |
| --- | --- |
| C | Zoom |

- Open settings

\`\`\`
<example>
\`\`\`

<script>blocked-script</script>
<a href="javascript:alert(1)" onclick="alert(2)">Link</a>
<img src="data:image/svg+xml;base64,AAAA" onerror="alert(3)">
<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">
`))
  for (const value of [zoomDemo, scrollDemo, badge, '<p align="center">', "<h1>Zoomify</h1>", "<table>", "<li>", "&lt;example&gt;", "data:image/gif;base64,"]) {
    assert.ok(html.includes(value), value)
  }
  assert.doesNotMatch(html, /blocked-script|javascript:|onclick|onerror|data:image\/svg|style=/i)
})
