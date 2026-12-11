import { Select } from "./components/ui/options"
import { CirclePlay, RotateCcw, Square } from "lucide-react"
import { useReducedMotion } from "motion/react"
import { Count } from "./animation"
import { memo, useEffect, useMemo, useState } from "react"
import { CartesianGrid, Line, LineChart, matchByDataKey, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts"
import { chartSeries, periods, type Metric } from "./monitoring"
import { Status } from "./app"
import { Button } from "./components/ui/button"
import { Card, Field, Toolbar } from "./components/ui/surfaces"
import { bytes, call, type Poll, type Run, type Sample, unknown } from "./lib"

const labels: Record<Metric, string> = {
  javaCpu: "CPU do Java", javaRam: "RAM do Java (RSS)",
  cpu: "CPU do sistema", ram: "RAM do sistema", tps: "Taxa de ticks", mspt: "Duração do tick",
  gpu: "GPU", read: "Leitura de disco", write: "Escrita em disco", rx: "Recepção de rede", tx: "Envio de rede",
}
const colors = { javaRam: "#84d2c2", cpu: "#a9c0ff", ram: "#84d2c2", tps: "#c5b0ef", mspt: "#ebbc82" }
const matchSample = matchByDataKey("time")
const throughput = ["read", "write", "rx", "tx"]
const ticks = (value: number) => value === 0 ? "Agora" : value % 60 === 0 ? `${value / 60} min` : `${value} s`

const Chart = memo(function Chart({ samples, metric, span, tall = false }: { samples: Sample[]; metric: Metric; span: number; tall?: boolean }) {
  const reduce = useReducedMotion()
  const unit = throughput.includes(metric) ? "MiB/s" : metric === "tps" ? "TPS" : metric === "mspt" ? "ms" : metric === "javaRam" ? "MiB" : "%"
  const color = colors[metric as keyof typeof colors] ?? colors.cpu
  const series = useMemo(() => chartSeries(samples, metric, span, unit.startsWith("MiB") ? 1024 ** 2 : 1),
    [samples, metric, span, unit])
  const value = series.at(-1)?.value
  const hasData = series.some(point => point.value !== null)
  return <Card className="min-w-0 p-3">
    <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-2">
      <h3 className="text-sm font-medium">{labels[metric]}</h3>
      <span className="font-mono text-xs text-muted-foreground"><Count value={value} suffix={` ${unit}`} /></span>
    </div>
    <div className={tall ? "h-[min(44vh,28rem)] min-h-48" : "h-36"} aria-label={`Histórico de ${labels[metric]}`}>
      {hasData ? <ResponsiveContainer width="100%" height="100%">
        <LineChart data={series} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid vertical={false} stroke="#2a3440" />
          <XAxis type="number" dataKey="age" domain={[-span, 0]} ticks={[-span, -span / 2, 0]} tickFormatter={ticks} fontSize={10} stroke="#a0aebe" />
          <YAxis width={36} domain={unit === "%" ? [0, 100] : metric === "tps" ? [0, 20] : [0, "auto"]} fontSize={10} stroke="#a0aebe" />
          <Tooltip labelFormatter={value => ticks(Math.round(Number(value)))}
            formatter={value => [`${Number(value).toLocaleString("pt-BR", { maximumFractionDigits: 2 })} ${unit}`, labels[metric]]}
            contentStyle={{ background: "#1c222b", border: "1px solid #2a3440", borderRadius: "6px" }}
            labelStyle={{ color: "#e8edf4" }} />
          <Line type="linear" dataKey="value" stroke={color} strokeWidth={1.8} connectNulls={false}
            dot={series.length === 1} isAnimationActive={!reduce} animationMatchBy={matchSample}
            animateNewValues={false} animationDuration={230} animationEasing="ease-out" />
        </LineChart>
      </ResponsiveContainer> : <p className="grid h-full place-items-center text-center text-sm text-muted-foreground">{!samples.length ? "Aguardando amostras…" : metric === "tps" || metric === "mspt"
        ? "Sem medições do Spark disponíveis" : "Sem medições disponíveis"}</p>}
    </div>
  </Card>
})

export function Dashboard({ shot, samples, run, busy, state, status, connected }: {
  shot?: Poll; samples: Sample[]; run: Run; busy: boolean; state: string; status: string; connected: boolean
}) {
  const snapshot = shot?.snapshot
  const [span, setSpan] = useState(300)
  const [modCount, setModCount] = useState<number>()
  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      try {
        if (!document.hidden) {
          const count = await call<number>("mod_count")
          if (active) setModCount(count)
        }
      } catch {
        if (active) setModCount(undefined)
      } finally {
        if (active) timer = setTimeout(refresh, 30000)
      }
    }
    void refresh()
    return () => { active = false; clearTimeout(timer) }
  }, [])
  const sample = connected && !shot?.telemetry_error ? samples.at(-1) : undefined
  const count = connected ? snapshot?.players?.length ?? snapshot?.external_status?.count : undefined
  const uptime = connected ? snapshot?.uptime : undefined
  const entries = [
    ["Jogadores", <Count value={count} />], ["Em atividade", uptime == null ? null : `${Math.floor(uptime / 3600)}h ${Math.floor(uptime % 3600 / 60)}min`],
    ["CPU do sistema", <Count value={sample?.cpu} suffix="%" />], ["Memória", <Count value={sample ? sample.used / (1024 ** 3) : null} suffix=" GiB" />],
    ["TPS / MSPT", !connected || (snapshot?.tps == null && snapshot?.mspt == null) ? null : <><Count value={snapshot?.tps} /> / <Count value={snapshot?.mspt} suffix=" ms" /></>], ["Mods ativos", <Count value={modCount} />],
  ] as const
  const canStop = connected && snapshot?.managed && !snapshot.backup && state !== "desligando"
  return <>
    <Card className="flex flex-wrap items-center justify-between gap-4 p-4">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2.5"><h2 className="heading">{shot?.name ?? "Servidor Minecraft"}</h2><Status state={state} label={status} /></div>
        <p className="mt-2 break-words text-sm text-muted-foreground">Minecraft {snapshot?.version ?? unknown}{snapshot?.loader ? ` · ${snapshot.loader}` : ""}</p>
        <p className="break-words text-sm text-muted-foreground">Supervisor {connected ? "conectado" : shot ? "reconectando" : "aguardando conexão"}</p>
        <p className="break-words text-sm text-muted-foreground">Playit {(connected ? snapshot?.agent : null) ?? unknown} · {shot?.address || snapshot?.playit_addresses[0] || "Endereço indisponível"}</p>
        {snapshot?.playit_error && <p className="text-sm text-[#edc188]">{snapshot.playit_error}</p>}
      </div>
      <Toolbar>
        <Button variant="default" disabled={busy || !connected || !["offline", "erro"].includes(state) || snapshot?.backup} onClick={() => void run("start")}><CirclePlay />Iniciar</Button>
        <Button disabled={busy || !canStop} onClick={() => void run("stop")}><Square />Desligar</Button>
        <Button disabled={busy || !canStop} onClick={() => void run("restart")}><RotateCcw />Reiniciar</Button>
      </Toolbar>
    </Card>
    <section aria-label="Métricas" className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
      {entries.map(([label, value]) => <Card key={label} className="p-3">
        <p className="text-xs text-muted-foreground">{label}</p>
        <p className="mt-1 text-lg font-semibold tabular-nums">{value ?? "—"}</p>
      </Card>)}
    </section>
    <section className="grid gap-2.5">
      <div className="flex flex-wrap items-baseline justify-between gap-2"><h2 className="heading">Telemetria</h2><Select aria-label="Período da telemetria" value={span} onChange={value => setSpan(Number(value))} options={periods.slice(1, 4)} /></div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {(["javaCpu", "javaRam", "tps", "mspt"] as const).map(metric => <Chart key={metric} samples={samples} metric={metric} span={span} />)}
      </div>
    </section>
    {!!shot?.diagnostics?.length && <Card className="p-4">
      <h2 className="heading">Diagnósticos recentes</h2>
      <ul className="mt-2 grid gap-2 text-sm">
        {shot.diagnostics.map(issue => <li key={issue.category}>
          <details className="min-w-0">
            <summary className="cursor-pointer">{issue.category} · {issue.severity} · {issue.description}</summary>
            <div className="mt-2 grid gap-1 text-muted-foreground">
              <p>Possível causa — {issue.cause}</p>
              <p>Sugestão — {issue.fix}</p>
              <code className="break-all">{issue.evidence}</code>
            </div>
          </details>
        </li>)}
      </ul>
    </Card>}
    <div className="grid gap-3 md:grid-cols-2">
      <Card className="p-4"><h2 className="heading">Jogadores conectados</h2><p className="mt-2 text-sm text-muted-foreground">{snapshot?.players ? snapshot.players.join(", ") || "Nenhum jogador conectado" : snapshot?.external_status?.sample?.length ? `Amostra: ${snapshot.external_status.sample.join(", ")}` : unknown}</p></Card>
      <Card className="p-4"><h2 className="heading">Últimos acontecimentos</h2><ul className="mt-2 grid gap-1 text-sm text-muted-foreground">{snapshot?.events.length ? snapshot.events.slice(0, 8).map((event, i) => <li key={i}>{event}</li>) : <li>Nenhum evento nesta sessão.</li>}</ul></Card>
    </div>
  </>
}

export function Hardware({ samples, connected, telemetryError }: { samples: Sample[]; connected: boolean; telemetryError?: string | null }) {
  const [metric, setMetric] = useState<Metric>("cpu")
  const [span, setSpan] = useState(300)
  const sample = connected && !telemetryError ? samples.at(-1) : undefined
  const usage = (process?: Sample["server"]) => process ? `${process.cpu == null ? unknown : process.cpu + "%"} CPU · ${bytes(process.ram)} RSS` : unknown
  const details = sample && [
    ["Sistema", `${sample.cpu}% CPU · ${bytes(sample.used)} em uso · ${bytes(sample.available)} disponíveis`],
    ["Servidor", usage(sample.server)], ["Cliente", usage(sample.client)],
    ["Heap JVM", sample.server ? `Comprometido ${bytes(sample.server.heap_committed)} · Inicial (-Xms) ${bytes(sample.server.heap_initial)} · Limite (-Xmx) ${bytes(sample.server.heap_max)}` : unknown],
    ["Núcleos", sample.cores.map((value, i) => `${i + 1}: ${value}%`).join(" · ")],
    ["Frequência", sample.mhz == null ? unknown : `${sample.mhz} MHz`],
    ["Temperaturas", Object.entries(sample.temperatures).map(([name, value]) => `${name}: ${value} °C`).join(" · ") || unknown],
    ["Swap", `${bytes(sample.swap)} / ${bytes(sample.swap_total)}`],
    ["Espaço livre", bytes(sample.disk)], ["Disco", `Leitura ${bytes(sample.read)}/s · Escrita ${bytes(sample.write)}/s`],
    ["Rede", `Recepção ${bytes(sample.rx)}/s · Envio ${bytes(sample.tx)}/s`],
    ["GPU", sample.gpu == null ? unknown : `${sample.gpu}% · ${sample.vram ?? "—"} / ${sample.vram_total ?? "—"} MiB · ${sample.gpu_temp ?? "—"} °C`],
  ]
  return <>
    <Toolbar>
      <Field label="Métrica"><Select aria-label="Métrica" value={metric} onChange={value => setMetric(value as Metric)} options={Object.entries(labels).map(([key, label]) => ({ value: key, label: label }))} /></Field>
      <Field label="Período"><Select aria-label="Período" value={span} onChange={value => setSpan(Number(value))} options={periods} /></Field>
    </Toolbar>
    {connected && telemetryError && <p className="notice" role="status">{telemetryError}</p>}
    <Chart samples={samples} metric={metric} span={span} tall />
    <Card className="p-4"><h2 className="heading">Leituras do sistema</h2>
      <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-[9rem_minmax(0,1fr)]">{details?.map(([label, value]) =>
        <div key={label} className="contents"><dt className="text-muted-foreground">{label}</dt><dd className="min-w-0 break-words">{value}</dd></div>
      ) ?? <dd className="text-muted-foreground">{connected ? "Aguardando amostras…" : "Aguardando conexão com o supervisor…"}</dd>}</dl>
    </Card>
  </>
}
