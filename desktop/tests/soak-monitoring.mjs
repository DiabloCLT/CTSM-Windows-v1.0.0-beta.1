// Runs the application history and subscription code over stdio without a WebView.
import { performance } from "node:perf_hooks"
import { createInterface } from "node:readline"
import { appendSample, chartSeries, monitor } from "../src/monitoring.ts"

const listeners = new Set()
const visibility = {
  hidden: false,
  addEventListener(_, callback) { listeners.add(callback) },
  removeEventListener(_, callback) { listeners.delete(callback) },
}
let history = []
let updates = 0
let peak = 0
let cleanup
let cancellations = 0
const dormant = () => new Promise(() => {})

for await (const raw of createInterface({ input: process.stdin })) {
  const { sample, cycle, hidden } = JSON.parse(raw)
  if (cycle || !cleanup) {
    if (cleanup) {
      cleanup()
      cancellations++
    }
    cleanup = monitor(visibility, dormant, () => { throw new Error("Consulta descartada reapareceu.") }, () => {})
    peak = Math.max(peak, listeners.size)
  }
  if (visibility.hidden !== hidden) {
    visibility.hidden = hidden
    for (const listener of listeners) listener()
  }
  if (sample && !hidden) {
    history = appendSample(history, sample)
    updates++
  }
  const start = performance.now()
  const span = [300, 900, 1800][cancellations % 3]
  const points = hidden ? [] : ["javaCpu", "javaRam", "tps", "mspt"].map(metric => chartSeries(history, metric, span, 1).length)
  if (history.length > 3601 || listeners.size !== 1) throw new Error("Limite do histórico ou dos listeners violado.")
  console.log(JSON.stringify({ history: history.length, listeners: listeners.size, peak, updates, cancellations, span,
    points, chart_ms: Number((performance.now() - start).toFixed(3)) }))
}
cleanup?.()
if (listeners.size) throw new Error("Listener permaneceu após o encerramento.")
