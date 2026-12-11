import { performance } from "node:perf_hooks"
import { chartSeries } from "../src/monitoring.ts"

const history = Array.from({ length: 1801 }, (_, time) => ({
  time, identity: time < 900 ? "first" : "second",
  server: { cpu: time % 25, ram: 512 * 1024 ** 2 },
  tps: 19.6, mspt: 35,
}))
const metrics = [["javaCpu", 1], ["javaRam", 1024 ** 2], ["tps", 1], ["mspt", 1]]
const batches = []
for (let batch = 0; batch < 110; batch++) {
  const start = performance.now()
  for (const [metric, divisor] of metrics) {
    if (chartSeries(history, metric, 1800, divisor).length !== 1802) throw new Error("Série inválida.")
  }
  if (batch >= 10) batches.push(performance.now() - start)
}
batches.sort((left, right) => left - right)
console.log(JSON.stringify({ amostras: history.length, graficos: metrics.length,
  preparacao_mediana_ms: Number(batches[50].toFixed(3)), preparacao_p95_ms: Number(batches[94].toFixed(3)) }))
