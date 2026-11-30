const assert = require("node:assert/strict")
const { readFileSync } = require("node:fs")
const path = require("node:path")
const { test } = require("node:test")
const vm = require("node:vm")

const html = readFileSync(path.join(__dirname, "../monitor.html"), "utf8")
const start = html.indexOf("function remoteDecisionView(")
const end = html.indexOf("function render(s)", start)
const view = vm.runInNewContext(html.slice(start, end) + ";remoteDecisionView", { local: String })

test("Un timeout histórico o actual deja de mostrarse como una espera", () => {
  const decision = {
    detail: "El servidor agotó el tiempo de espera de 7.27995 s",
    requested_at: 3007.6, completed_at: 3015, ready: 3007.6,
  }
  for (const status of ["timeout", "error"]) {
    const result = view({ status: { state: "ok" }, decision: { ...decision, status }, accepting: false })
    assert.equal(result.signal, "Tiempo de espera agotado")
    assert.match(result.rationale, /No se hizo una apuesta simulada/)
    assert.equal(result.timing, "Consulta finalizada · 3015 · 7.40 s")
  }
})

test("La vista distingue una consulta pendiente, una ventana sin consulta y una abstención", () => {
  const decision = { status: "pending", requested_at: 3002 }
  assert.equal(view({ decision, accepting: true }).signal, "Consultando al LLM")
  assert.equal(view({ decision, accepting: false }).signal, "Plazo de apertura cerrado")
  const historical = view({ status: { state: "error", detail: "Error de otra ventana" }, accepting: false })
  assert.equal(historical.signal, "Sin consulta al LLM")
  assert.equal(historical.timing, "")
  const valid = view({ decision: { action: "abstain", completed_at: 3010, rationale: "La señal es débil." } })
  assert.equal(valid.signal, "Abstención")
  assert.equal(valid.timing, "Respuesta validada · 3010")
})

test("La respuesta después de 15 segundos indica si seguía dentro del plazo de exploración", () => {
  const request = { start: 3000, status: "pending", requested_at: 3006, entry_window_seconds: 30 }
  assert.match(view({ decision: request, accepting: true }).timing, /Hasta 30 s/)
  assert.match(view({ decision: { ...request, action: "Up", completed_at: 3022 } }).timing, /Plazo ampliado/)
  assert.doesNotMatch(view({ decision: { ...request, action: "Up", completed_at: 3031 } }).timing, /Plazo ampliado/)
})
