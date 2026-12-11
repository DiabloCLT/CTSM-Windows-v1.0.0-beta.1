import assert from "node:assert/strict"
import { test } from "node:test"
import { appendSample, chartSeries, monitor, periods } from "../src/monitoring.ts"

test("history is bounded by time and sample count, and retains valid zero", () => {
  let history = Array.from({ length: 3900 }, (_, i) => ({ time: i / 2, server: { cpu: 0 } }))
  history = appendSample(history, { time: 2000, server: { cpu: 0 } })
  assert.equal(history.length, 3601)
  assert.equal(chartSeries(history, "javaCpu", 300, 1).at(-1).value, 0)
  assert.equal(appendSample(history, { time: 9000 }).length, 1)
  assert.equal(appendSample(history, { time: 1 }).length, 1)
  assert.deepEqual(periods.slice(1, 4).map(period => period.value), ["300", "900", "1800"])
})

test("Java history breaks on restart and all charts break on a missed interval", () => {
  const history = [
    { time: 0, identity: "one", cpu: 2, server: { cpu: 0 } },
    { time: 2, identity: "two", cpu: 4, server: { cpu: null } },
    { time: 5, identity: "two", cpu: 8, server: { cpu: 1 }, gap: true },
  ]
  assert.deepEqual(chartSeries(history, "javaCpu", 300, 1).map(point => point.value), [0, null, null, null, 1])
  assert.deepEqual(chartSeries(history, "cpu", 300, 1).map(point => point.value), [2, 4, null, 8])
})

test("poll reconnects with cursor, respects visibility, and removes its listener", async () => {
  let listener
  let removed = false
  const visibility = {
    hidden: false,
    addEventListener(_, callback) { listener = callback },
    removeEventListener(_, callback) { assert.equal(callback, listener); removed = true },
  }
  const requests = []
  let failures = 0
  const observed = []
  let resume
  let second
  const pending = new Promise(resolve => { second = resolve })
  const done = new Promise(resolve => { resume = resolve })
  const cleanup = monitor(visibility, async input => {
    requests.push(input)
    if (requests.length === 2) throw new Error("desconectado")
    if (requests.length >= 4) return pending
    return { snapshot: { stream: requests.length === 1 ? "old" : "new", lines: [[7, "console"]] }, sample: {} }
  }, (_, changed, gap) => {
    observed.push({ changed, gap })
    if (observed.length === 2) resume()
  }, () => { failures++ }, { visible: 5, hidden: 5, failure: 5 })
  try {
    await done
    assert.equal(failures, 1)
    assert.equal(requests[2].since, 7)
    assert.equal(requests[2].stream, "old")
    assert.deepEqual(observed, [{ changed: true, gap: false }, { changed: true, gap: true }])
    visibility.hidden = true
    listener()
    await new Promise(resolve => setTimeout(resolve, 15))
    assert.equal(requests[3].hidden, true)
  } finally {
    cleanup()
  }
  second({ snapshot: { stream: "new", lines: [] } })
  await new Promise(resolve => setTimeout(resolve, 10))
  assert.equal(observed.length, 2)
  assert.equal(removed, true)
})

test("invalid telemetry does not contaminate the history or chart", () => {
  const history = [{ time: 1, cpu: Infinity }]
  assert.equal(appendSample(history, { time: NaN }), history)
  assert.equal(chartSeries(history, "cpu", 300, 1)[0].value, null)
})

test("repeated mounting removes all subscriptions, including while an IPC call is pending", async () => {
  const listeners = new Set()
  const visibility = {
    hidden: false,
    addEventListener(_, listener) { listeners.add(listener) },
    removeEventListener(_, listener) { listeners.delete(listener) },
  }
  let completed = 0
  let resolve
  const pending = new Promise(done => { resolve = done })
  for (let index = 0; index < 40; index++) {
    const stop = monitor(visibility, () => pending, () => { completed++ }, () => {})
    assert.equal(listeners.size, 1)
    stop()
    assert.equal(listeners.size, 0)
  }
  resolve({ snapshot: { stream: "fixture", lines: [] } })
  await Promise.resolve()
  assert.equal(completed, 0)
})

test("cancellation clears a telemetry timer and removes the visibility listener", async () => {
  const listeners = new Set()
  let calls = 0
  const visibility = {
    hidden: false,
    addEventListener(_, listener) { listeners.add(listener) },
    removeEventListener(_, listener) { listeners.delete(listener) },
  }
  const cancel = monitor(visibility, async () => {
    calls++
    return { interval: 1, sample: null, snapshot: { stream: "selected", lines: [] } }
  }, () => {}, () => {}, { visible: 5, hidden: 5, failure: 5 })
  await Promise.resolve()
  cancel()
  await new Promise(resolve => setTimeout(resolve, 20))
  assert.equal(calls, 1)
  assert.equal(listeners.size, 0)
})
