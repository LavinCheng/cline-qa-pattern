import { createTool, type AgentPlugin } from "@cline/core"

// All coordinates are synthetic grid units. Never scale from customer data.
type Box = [layer: "A" | "B", x1: number, y1: number, x2: number, y2: number]
type Verdict = "PASS" | "FAIL"
type Pattern = {
  id: string
  family: string
  expected: Verdict
  boxes?: Box[]
  parameters?: { width: string; length: string; fingers: number; ring: boolean }
}
const families = ["width", "spacing", "enclosure", "pcell"]
const patterns: Pattern[] = []
for (const offset of [-1, 0, 1]) {
  const n = 10 + offset
  const expected = offset < 0 ? "FAIL" : "PASS"
  const suffix = ["LOW", "AT", "HIGH"][offset + 1]
  patterns.push(
    { id: "W_" + suffix, family: "width", expected,
      boxes: [["A", 0, 0, n, 40]] },
    { id: "S_" + suffix, family: "spacing", expected,
      boxes: [["A", 0, 0, 20, 40], ["A", 20 + n, 0, 40 + n, 40]] },
    { id: "E_" + suffix, family: "enclosure", expected,
      boxes: [["A", 0, 0, 60, 60], ["B", n, 20, n + 20, 40]] },
  )
}
let serial = 0
for (const width of ["small", "large"])
  for (const length of ["short", "long"])
    for (const fingers of [1, 2, 4])
      for (const ring of [false, true])
        patterns.push({
          id: "P" + String(++serial).padStart(2, "0"), family: "pcell",
          expected: "PASS", parameters: { width, length, fingers, ring },
        })

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}
const invalid = { error: "INVALID_INPUT", hint: "Use only predefined IDs and PASS/FAIL. Never submit raw PDK data." }
const suites = ["all", ...families]
const suiteSchema = { type: "string", enum: suites }
const ids = patterns.map(p => p.id)
function select(input: unknown, compare: boolean) {
  if (!record(input) || !Object.hasOwn(input, "suite") ||
      Object.keys(input).length !== (compare ? 2 : 1) ||
      (compare && !Object.hasOwn(input, "results")) ||
      typeof input.suite !== "string" || !suites.includes(input.suite)) return
  return patterns.filter(p => input.suite === "all" || p.family === input.suite)
}

const plugin: AgentPlugin = {
  name: "qa-pattern",
  manifest: { capabilities: ["tools"] },
  setup(api) {
    api.registerTool(createTool({
      name: "qa_pattern_generate",
      description: "Generate synthetic PDK QA cases only. Never request real dimensions, PDK files or identifiers.",
      inputSchema: {
        type: "object", additionalProperties: false,
        properties: { suite: suiteSchema }, required: ["suite"],
      },
      execute: async (input: unknown) => {
        const cases = select(input, false)
        if (!cases) return invalid
        return {
          synthetic: true, count: cases.length,
          convention: "Independent cells. Boxes [layer,x1,y1,x2,y2]. Minimum 10 synthetic units inclusive. A encloses B. PCell assumes all combinations legal; PASS means creation succeeded.",
          cases,
        }
      },
    }))
    api.registerTool(createTool({
      name: "qa_pattern_compare",
      description: "Compare sanitized QA verdicts. Use offline-exported results only. Never read or submit raw reports.",
      inputSchema: {
        type: "object", additionalProperties: false, required: ["suite", "results"],
        properties: {
          suite: suiteSchema,
          results: {
            type: "array", minItems: 1, maxItems: ids.length,
            items: {
              type: "object", additionalProperties: false, required: ["id", "actual"],
              properties: { id: { type: "string", enum: ids }, actual: { type: "string", enum: ["PASS", "FAIL"] } },
            },
          },
        },
      },
      execute: async (input: unknown) => {
        const cases = select(input, true)
        if (!cases || !record(input) || !Array.isArray(input.results) ||
            !input.results.length || input.results.length > cases.length) return invalid
        const seen = new Map<string, Verdict>()
        for (const row of input.results) {
          if (!record(row) || Object.keys(row).length !== 2 ||
              !Object.hasOwn(row, "id") || !Object.hasOwn(row, "actual") ||
              typeof row.id !== "string" || !cases.some(p => p.id === row.id) || seen.has(row.id) ||
              (row.actual !== "PASS" && row.actual !== "FAIL")) return invalid
          seen.set(row.id, row.actual)
        }
        const missing = cases.filter(p => !seen.has(p.id)).map(p => p.id)
        const mismatches = cases.filter(p => seen.has(p.id) && seen.get(p.id) !== p.expected)
          .map(({ id, expected }) => ({ id, expected, actual: seen.get(id) }))
        return {
          status: mismatches.length ? "MISMATCH" : missing.length ? "INCOMPLETE" : "MATCH",
          total: cases.length, matched: seen.size - mismatches.length, missing, mismatches,
        }
      },
    }))
  },
}
export default plugin
