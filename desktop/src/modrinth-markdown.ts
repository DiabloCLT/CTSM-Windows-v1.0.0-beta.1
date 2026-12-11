import type { Element, Root } from "hast"
import rehypeRaw from "rehype-raw"
import rehypeSanitize, { defaultSchema } from "rehype-sanitize"
import remarkGfm from "remark-gfm"
import remarkParse from "remark-parse"
import remarkRehype from "remark-rehype"
import { unified } from "unified"
import type { Project } from "./modrinth-api"

const imageData = /^data:image\/(?:gif|webp|png|jpeg);base64,[a-z0-9+/]+={0,2}$/i

export const markdownSchema: NonNullable<Parameters<typeof rehypeSanitize>[0]> = {
  ...defaultSchema,
  tagNames: [...(defaultSchema.tagNames ?? []), "center"],
  strip: ["script", "style", "iframe", "object", "embed", "svg", "math"],
  attributes: {
    ...defaultSchema.attributes,
    "*": [...(defaultSchema.attributes?.["*"] ?? []).filter(attribute => attribute !== "align"),
      ["align", "left", "center", "right", "justify"]],
    img: [...(defaultSchema.attributes?.img ?? []).filter(attribute => attribute !== "srcSet"), "width", "height"],
  },
  protocols: { ...defaultSchema.protocols, href: ["http", "https"], src: ["https", "data"] },
}

function* elements(tree: Root | Element): Generator<Element> {
  for (const child of tree.children) {
    if (child.type !== "element") continue
    yield child
    yield* elements(child)
  }
}

export function markdownAlignment() {
  return (tree: Root) => {
    for (const element of elements(tree)) {
      const style = element.properties.style
      if (typeof style !== "string") continue
      const alignment = /(?:^|;)\s*text-align\s*:\s*(left|center|right|justify)\s*(?=;|$)/i.exec(style)
      if (alignment) element.properties.align = alignment[1].toLowerCase()
    }
  }
}

export function imageSource(src: string) {
  if (imageData.test(src)) return src
  try {
    const url = new URL(src)
    if (url.protocol === "https:" && !url.username && !url.password) return url.href
  } catch {
    // Relative image references have no reliable base in a project description.
  }
  return undefined
}

function gifSource(src: string) {
  const url = imageSource(src)
  if (!url) return undefined
  if (/^data:image\/gif;/i.test(url) || /^https:/.test(url) && /\.gif$/i.test(new URL(url).pathname)) return url
}

const markdown = unified().use(remarkParse).use(remarkGfm)
  .use(remarkRehype, { allowDangerousHtml: true }).use(rehypeRaw).use(rehypeSanitize, markdownSchema)

export function animatedBanner(project: Project) {
  const gallery = project.gallery ?? []
  for (const image of [...gallery.filter(image => image.featured), ...gallery.filter(image => !image.featured)]) {
    const gif = (image.raw_url && gifSource(image.raw_url)) || gifSource(image.url)
    if (gif) return gif
  }
  if (!project.body) return undefined
  const tree = markdown.runSync(markdown.parse(project.body)) as Root
  for (const element of elements(tree)) {
    if (element.tagName !== "img" || typeof element.properties.src !== "string") continue
    const gif = gifSource(element.properties.src)
    if (gif) return gif
  }
  return undefined
}
