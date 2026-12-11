import type { Poll, Sample } from "./lib"

export const periods = [
  { value: "60", label: "1 minuto" }, { value: "300", label: "5 minutos" },
  { value: "900", label: "15 minutos" }, { value: "1800", label: "30 minutos" },
  { value: "3600", label: "1 hora" },
]

export function appendSample(history: Sample[], sample: Sample) {
  if (!Number.isFinite(sample.time)) return history
  const last = history.at(-1)
  const recent = last && sample.time < last.time ? [] : history
  const first = recent.findIndex(item => item.time >= sample.time - 3600)
  return [...(first < 0 ? [] : recent.slice(Math.max(first, recent.length - 3600))), sample]
}

export type Metric = "javaCpu" | "javaRam" | "cpu" | "ram" | "tps" | "mspt" | "gpu" | "read" | "write" | "rx" | "tx"

export function chartSeries(samples: Sample[], metric: Metric, span: number, divisor: number) {
  const latest = samples.at(-1)?.time
  if (latest === undefined) return []
  const processMetric = metric === "javaCpu" || metric === "javaRam" || metric === "tps" || metric === "mspt"
  const series: { time: number; age: number; value: number | null }[] = []
  let previous: Sample | undefined
  for (const sample of samples) {
    if (sample.time < latest - span) continue
    if (previous && (sample.gap || (processMetric && sample.identity !== previous.identity))) {
      const time = (previous.time + sample.time) / 2
      series.push({ time, age: time - latest, value: null })
    }
    const value = metric === "javaCpu" ? sample.server?.cpu : metric === "javaRam" ? sample.server?.ram : sample[metric]
    series.push({ time: sample.time, age: sample.time - latest, value: typeof value === "number" && Number.isFinite(value) ? value / divisor : null })
    previous = sample
  }
  return series
}

type Visibility = Pick<Document, "hidden" | "addEventListener" | "removeEventListener">
type Cursor = { since: number; stream: string | null }

export function monitor(
  visibility: Visibility,
  poll: (input: Cursor & { hidden: boolean }) => Promise<Poll>,
  update: (result: Poll, changed: boolean, gap: boolean) => void,
  failure: (error: unknown) => void,
  delays = { visible: 2000, hidden: 15000, failure: 5000 },
) {
  let cursor: Cursor = { since: 0, stream: null }
  let timer: ReturnType<typeof setTimeout> | undefined
  let active = true
  let running = false
  let gap = false

  async function tick() {
    running = true
    let retry = false
    let hasMore = false
    let delayVisible = delays.visible
    try {
      const result = await poll({ ...cursor, hidden: visibility.hidden })
      if (!active) return
      const { snapshot } = result
      if (result.interval === 1) delayVisible = Math.min(delayVisible, 1000)
      const changed = cursor.stream !== snapshot.stream
      cursor = { since: snapshot.lines.at(-1)?.[0] ?? (changed ? 0 : cursor.since), stream: snapshot.stream }
      hasMore = snapshot.lines.length === 300
      update(visibility.hidden && result.sample ? { ...result, sample: null } : result, changed, gap)
      if (!visibility.hidden && result.sample) gap = false
    } catch (error) {
      retry = true
      gap = true
      if (active) failure(error)
    } finally {
      running = false
      if (active) {
        const delay = visibility.hidden ? delays.hidden : retry ? delays.failure : hasMore ? 250 : delayVisible
        timer = setTimeout(() => void tick(), delay)
      }
    }
  }

  function visibilityChanged() {
    if (visibility.hidden) gap = true
    clearTimeout(timer)
    if (!running && active) timer = setTimeout(() => void tick(), visibility.hidden ? delays.hidden : 0)
  }

  visibility.addEventListener("visibilitychange", visibilityChanged)
  void tick()
  return () => {
    active = false
    clearTimeout(timer)
    visibility.removeEventListener("visibilitychange", visibilityChanged)
  }
}
