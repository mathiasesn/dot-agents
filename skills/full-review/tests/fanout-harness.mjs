// Stub run of ~/.claude/workflows/full-review-fanout.js: node fanout-harness.mjs [path to the workflow]
import { readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import assert from 'node:assert/strict'
const src = readFileSync(process.argv[2] || `${homedir()}/.claude/workflows/full-review-fanout.js`, 'utf8').replace('export const meta', 'const meta')
const calls = []
let verify1Tries = 0
const F = (severity, path, behavioral, raisedBy = ['ocr']) => ({ severity, path, lines: '1-2', category: 'bug', title: path, problem: 'p', impact: 'i', fix: 'f', raisedBy, live: 'not tested', behavioral })
const res = (...r) => ({ results: r.map(([n, verdict, detail, proof, behavioral, regression]) => ({ n, verdict, detail, ...(proof ? { proof } : {}), ...(behavioral === undefined ? {} : { behavioral }), ...(regression ? { regression } : {}) })) })
async function agent(prompt, o) {
  calls.push(o.label)
  assert.equal(o.agentType, 'general-purpose')
  const l = o.label
  if (l.startsWith('review:')) { if (l === 'review:live') throw new Error('boom'); return 'NO FINDINGS' }
  if (l === 'merge') { assert.match(prompt, /REVIEWER FAILED/); assert.match(prompt, /references\/merge-and-verify\.md and do items 1 and 2/); assert.equal(o.model, 'opus'); return { findings: [F('high', 'a.py', true), F('critical', 'a.py', true), F('low', 'b.py', true), F('medium', 'c.py', true, ['live']), F('high', 'd.py', true), F('medium', 'e.py', true), F('medium', 'e.py', true)], reviewers: [], liveHeader: [], leftovers: [], semgrepSuppressed: [], semgrepFailed: '' } }
  if (l === 'verify:1') { assert.equal(o.model, 'sonnet'); if (++verify1Tries === 1) return null; return res([1, 'REFUTED', 'nope'], [2, 'PROVEN', 'crash', '/p/2/run.sh', true, 'yes'], [3, 'CONFIRMED', 'quoted', null, false], [4, 'PROVEN', 'live repro', '/p/4/run.sh'], [5, 'UNVERIFIED', 'needs prod']) }
  if (l === 'verify:2') return res([6, 'NOT REPRODUCED', 'passed', '/p/6/run.sh'], [7, 'PROVEN', 'gap at head and base', '/p/7/run.sh', true, 'no'])
  if (l === 'second-look:1') { assert.equal(o.model, 'opus'); assert.match(prompt, /Earlier verdict \(may be wrong\): REFUTED: nope/); assert.doesNotMatch(prompt, /^2\. /m); return res([1, 'PROVEN', 'real', '/p/1/run.sh'], [5, 'UNVERIFIED', 'still needs prod']) }
  if (l === 'proof-check:1') return res([1, 'REJECTED', 'mocks code'], [2, 'UPHELD', 'ok'], [4, 'UPHELD', 'ok'])
  if (l === 'proof-check:2') return res([7, 'UPHELD', 'ok'])
  throw new Error('unexpected ' + l)
}
async function parallel(ts) { return Promise.all(ts.map(t => t().catch(() => null))) }
async function pipeline(items, ...stages) { return Promise.all(items.map(async (it, i) => { let v = it; try { for (const s of stages) v = await s(v, it, i); return v } catch { return null } })) }
const args = { repoDir: '/r', diffCmd: 'git diff a..b', contextFile: '/c.md', scratchpad: '/s', reviewers: ['ocr', 'live', 'context'].map(key => ({ key, prompt: key })) }
const body = new Function('agent', 'parallel', 'pipeline', 'phase', 'log', 'args', `return (async () => {${src}})()`)
const out = await body(agent, parallel, pipeline, () => {}, m => console.log('log:', m), args)
const by = Object.fromEntries(out.findings.map(f => [f.n, f]))
assert.equal(verify1Tries, 2)
assert.deepEqual([by[1].bucket, by[1].verified, by[1].secondLook], ['unverified', 'no (proof rejected: mocks code)', true])
assert.deepEqual([by[2].bucket, by[2].verified], ['main', 'proven: crash (proof: /p/2/run.sh)'])
assert.deepEqual([by[3].bucket, by[3].verified], ['main', 'quoted'])
assert.deepEqual([by[4].bucket, by[4].verified], ['main', 'reproduced live, re-run: live repro'])
assert.deepEqual([by[5].bucket, by[5].verified], ['unverified', 'no (still needs prod)'])
assert.deepEqual([by[6].bucket, by[6].severity], ['unverified', 'low'])
// Regression rule: proven at head and at base -> not caused by this change; a regression stays main
assert.deepEqual([by[7].bucket, by[7].regression, by[7].verified], ['preexisting', 'no', 'proven: gap at head and base (proof: /p/7/run.sh)'])
assert.deepEqual([by[2].regression, by[3].regression], ['yes', 'unknown'])
// empty args rejected
await assert.rejects(new Function('agent','parallel','pipeline','phase','log','args', `return (async () => {${src}})()`)(agent, parallel, pipeline, () => {}, () => {}, {}), /missing args/)
console.log('OK', calls.join(' '))
