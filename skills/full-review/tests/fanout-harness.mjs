// Stub run of workflows/full-review-fanout.js in the same checkout: node fanout-harness.mjs [path to the workflow]
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, statSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { execFileSync, spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
const src = readFileSync(process.argv[2] || new URL('../../../workflows/full-review-fanout.js', import.meta.url), 'utf8').replace('export const meta', 'const meta')
const F = (severity, path, behavioral, raisedBy = ['ocr']) => ({ severity, path, lines: '1-2', category: 'bug', title: path, problem: 'p', impact: 'i', fix: 'f', raisedBy, live: 'not tested', behavioral })
const res = (...r) => ({ results: r.map(([n, verdict, detail, proof, behavioral, regression]) => ({ n, verdict, detail, ...(proof ? { proof } : {}), ...(behavioral === undefined ? {} : { behavioral }), ...(regression ? { regression } : {}) })) })
const merged = findings => ({ findings, reviewers: [], liveHeader: [], leftovers: [], semgrepSuppressed: [], semgrepFailed: '' })
const baseArgs = { repoDir: '/r', diffCmd: 'git diff a..b', contextFile: '/c.md', scratchpad: '/s', skillDir: '/skill', reviewers: ['ocr', 'code-review', 'security', 'live', 'context', 'codex'].map(key => ({ key, prompt: key })) }
const parallel = ts => Promise.all(ts.map(t => t().catch(() => null)))
const pipeline = (items, ...stages) => Promise.all(items.map(async (it, i) => { let v = it; try { for (const s of stages) v = await s(v, it, i); return v } catch { return null } }))

// Runs the workflow; handler(label, prompt, opts, tries) answers each agent call (throw = agent error).
// installed = false: the review-* agent types do not exist on this machine.
// early(label, tries) answers before the built-in reviewer replies; undefined falls through.
async function runWf(handler, args = baseArgs, installed = true, early = () => undefined) {
  const types = [], calls = [], tries = {}, prompts = {}, pins = []
  const agent = async (prompt, o) => {
    pins.push({ label: o.label, agentType: o.agentType, model: o.model, effort: o.effort })
    if (!installed && o.agentType !== 'general-purpose') throw new Error(`agent({agentType}): agent type '${o.agentType}' not found. Available agents: general-purpose`)
    calls.push(o.label)
    tries[o.label] = (tries[o.label] || 0) + 1
    const slim = /^(merge|proof-check)/.test(o.label) ? 'review-clerk' : /^(verify|second-look|review:(context|codex)$)/.test(o.label) ? 'review-worker' : 'general-purpose'
    types.push([o.label, o.agentType, installed && tries[o.label] === 1 ? slim : 'general-purpose'])
    prompts[o.label] = prompt
    const reply = early(o.label, tries[o.label])
    if (reply !== undefined) return reply
    if (tries[o.label] === 1 && /^(review:context|proof-check:1)$/.test(o.label)) throw new Error('first try fails')
    if (o.label.startsWith('review:') && o.label !== 'review:live') return 'NO FINDINGS'
    if (o.label === 'review:live') throw new Error('boom')
    return handler(o.label, prompt, o, tries[o.label])
  }
  const body = new Function('agent', 'parallel', 'pipeline', 'phase', 'log', 'args', `return (async () => {${src}})()`)
  const out = await body(agent, parallel, pipeline, () => {}, () => {}, args)
  // Checked here, not in agent(): the workflow catches and retries anything agent() throws
  for (const [label, got, want] of types) assert.equal(got, want, `${label}: slim type first, general-purpose on retry`)
  return { out, calls, tries, prompts, pins, by: Object.fromEntries(out.findings.map(f => [f.n, f])) }
}
const unexpected = l => { throw new Error('unexpected ' + l) }

// A: main path, verdict sorting, Sonnet retry, second look, proof check
{
  const { out, by, tries, prompts } = await runWf((l, prompt, o, t) => {
    if (l === 'merge') { assert.match(prompt, /REVIEWER FAILED: boom/); assert.match(prompt, /\/skill\/references\/merge-and-verify\.md and do items 1 and 2/); assert.equal(o.model, 'opus'); return merged([F('high', 'a.py', true), F('critical', 'a.py', true), F('low', 'b.py', true), F('medium', 'c.py', true, ['live']), F('high', 'd.py', true), F('medium', 'e.py', true), F('medium', 'e.py', true)]) }
    if (l === 'verify:1') { assert.equal(o.model, 'sonnet'); if (t === 1) return null; return res([1, 'REFUTED', 'nope'], [2, 'PROVEN', 'crash', '/p/2/run.sh', true, 'yes'], [3, 'CONFIRMED', 'quoted', null, false], [4, 'PROVEN', 'live repro', '/p/4/run.sh'], [5, 'UNVERIFIED', 'needs prod']) }
    if (l === 'verify:2') return res([6, 'NOT REPRODUCED', 'passed', '/p/6/run.sh'], [7, 'PROVEN', 'gap at head and base', '/p/7/run.sh', true, 'no'])
    if (l === 'second-look:1') { assert.equal(o.model, 'opus'); assert.match(prompt, /Earlier verdict \(may be wrong\): REFUTED: nope/); assert.doesNotMatch(prompt, /^2\. /m); return res([1, 'PROVEN', 'real', '/p/1/run.sh'], [5, 'UNVERIFIED', 'still needs prod']) }
    if (l === 'proof-check:1') return res([1, 'REJECTED', 'mocks code'], [2, 'UPHELD', 'ok'], [4, 'UPHELD', 'ok'])
    if (l === 'proof-check:2') return res([7, 'UPHELD', 'ok'])
    unexpected(l)
  })
  assert.equal(tries['verify:1'], 2)
  assert.equal(tries['review:live'], 2, 'failed reviewers are retried once')
  assert.match(prompts['review:ocr'], /ocr/)
  assert.deepEqual([out.verifyFailed, out.proofCheckFailed, out.secondLookFailed], [false, false, false])
  assert.deepEqual([by[1].bucket, by[1].verified, by[1].secondLook], ['unverified', 'no (proof rejected: mocks code)', true])
  assert.deepEqual([by[2].bucket, by[2].verified], ['main', 'proven: crash (proof: /p/2/run.sh)'])
  assert.deepEqual([by[3].bucket, by[3].verified], ['main', 'quoted'])
  assert.deepEqual([by[4].bucket, by[4].verified], ['main', 'reproduced live, re-run: live repro (proof: /p/4/run.sh)'])
  assert.deepEqual([by[5].bucket, by[5].verified], ['unverified', 'no (still needs prod)'])
  assert.deepEqual([by[6].bucket, by[6].severity], ['unverified', 'low'])
  // Regression rule: proven at head and at base -> not caused by this change; a regression stays main
  assert.deepEqual([by[7].bucket, by[7].regression, by[7].verified], ['preexisting', 'no', 'proven: gap at head and base (proof: /p/7/run.sh)'])
  assert.deepEqual([by[2].regression, by[3].regression], ['yes', 'unknown'])
}

// A follow-up's diff starts at the last review, so the base to test regressions against is passed on its own
for (const [args, want, branch] of [[{ ...baseArgs, regressionBase: 'cafe123' }, true], [baseArgs, false, '<default branch>'], [{ ...baseArgs, pr: { number: 1, baseBranch: 'parent' } }, false, 'parent']]) {
  const { prompts } = await runWf(l => {
    if (l === 'merge') return merged([F('medium', 'a.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'yes'])
    if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
    unexpected(l)
  }, args)
  assert.equal(prompts['verify:1'].includes('Regression base: cafe123'), want)
  // Not passed: the verifier works it out, so a bug from the branch's earlier commits isn't filed as pre-existing
  // The "unless" keeps a merged-in base from moving the comparison to the Diff's start
  assert.equal(prompts['verify:1'].includes(`\`git merge-base origin/${branch} <the Diff's end>\`, unless the Diff's start is an ancestor of that commit and not equal to it; then the Diff's start`), !want)
}

// A whole-file review has no base: no commit to test at, and the bug stays in the main list
{
  const { prompts, by } = await runWf(l => {
    if (l === 'merge') return merged([F('critical', 'a.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'unknown'])
    if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
    unexpected(l)
  }, { ...baseArgs, regressionBase: 'none' })
  assert.match(prompts['verify:1'], /^- Regression base: none \(whole-file review: answer `regression: unknown`\)$/m)
  assert.equal(by[1].bucket, 'main')
}

// Two reviews in one session share the scratchpad: the second must not overwrite the first one's proofs
{
  const dirOf = async (path, args = baseArgs) => {
    const { out, prompts } = await runWf(l => {
      if (l === 'merge') return merged([F('high', path, true)])
      if (l === 'verify:1') return res([1, 'UNVERIFIED', 'x'])
      if (l === 'second-look:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'yes'])
      if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
      unexpected(l)
    }, args)
    for (const l of ['verify:1', 'second-look:1', 'proof-check:1']) assert.ok(prompts[l].includes(`- Scratchpad: ${out.proofDir.replace(/\/full-review-verify$/, '')}\n`), l)
    return out.proofDir
  }
  const a = await dirOf('a.py')
  assert.match(a, /^\/s\/review-[0-9a-z]+\/full-review-verify$/)
  assert.equal(await dirOf('a.py'), a, 'a resumed run keeps its directory')
  assert.notEqual(await dirOf('b.py'), a)
  assert.notEqual(await dirOf('a.py', { ...baseArgs, diffCmd: 'git diff b..c' }), a)
}

// The verifier and the proof checker are told when the code is someone else's; leaving it out counts as untrusted, whatever the target
for (const [extra, want] of [[{ untrusted: true }, true], [{ pr: { number: 1, baseBranch: 'main' } }, true], [{ pr: { number: 1, baseBranch: 'main' }, untrusted: false }, false], [{}, true], [{ untrusted: false }, false]]) {
  const { prompts } = await runWf(l => {
    if (l === 'merge') return merged([F('medium', 'a.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'yes'])
    if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
    unexpected(l)
  }, { ...baseArgs, ...extra })
  for (const l of ['verify:1', 'proof-check:1']) assert.equal(prompts[l].includes('- Untrusted: '), want, `${l} ${JSON.stringify(extra)}`)
}

// B: batching keeps a file together, REFUTED drops, CONFIRMED behavior is unverified,
// missing verdicts, a verifier failing twice, a stale Sonnet proof after the second look
{
  const { out, by, calls, tries, prompts } = await runWf((l, prompt, o, t) => {
    if (l === 'merge') return merged([F('medium', 'x.py', true), F('medium', 'x.py', true), F('medium', 'x.py', true), F('critical', 'y.py', true), F('medium', 'y.py', true), F('medium', 'y.py', true), F('critical', 'z.py', true), F('critical', 'z.py', true), F('medium', 'z.py', false)])
    if (l === 'verify:1') { assert.match(prompt, /^3\. /m); assert.doesNotMatch(prompt, /^4\. /m); return res([1, 'REFUTED', 'nope'], [2, 'CONFIRMED', 'quoted', null, true]) }
    if (l === 'verify:2') return null
    if (l === 'verify:3') return res([7, 'NOT REPRODUCED', 'passed', '/sonnet/run.sh', true, 'no'], [8, 'REFUTED', 'nah'], [9, 'CONFIRMED', 'quoted', null, false])
    if (l === 'second-look:3') { if (t === 1) return null; return res([7, 'PROVEN', 'real crash']) }
    unexpected(l)
  })
  assert.deepEqual([tries['verify:2'], tries['second-look:3']], [2, 2])
  assert.ok(!calls.includes('second-look:2'), 'no second look for rows whose verifier failed')
  assert.deepEqual([out.verifyFailed, out.proofCheckFailed, out.secondLookFailed], [true, false, false])
  assert.deepEqual([by[1].bucket, by[2].bucket, by[3].bucket, by[3].verified], ['dropped', 'unverified', 'unverified', 'no (verifier gave no verdict for this finding)'])
  assert.deepEqual([4, 5, 6].map(n => [by[n].bucket, by[n].verified]), [4, 5, 6].map(() => ['unverified', 'no (verifier failed)']))
  assert.deepEqual([by[7].bucket, by[7].verified, by[7].regression], ['unverified', 'no (proven without a proof path)', 'unknown'])
  assert.deepEqual([by[8].bucket, by[8].verified], ['unverified', 'no (second look gave no verdict)'])
  assert.deepEqual([by[9].bucket, by[9].verified], ['main', 'quoted'])
  assert.ok(!calls.includes('proof-check:3'), 'second look must not reuse the stale Sonnet proof')
}

// Proof paths: missing and blank never reach the checker; valid paths still do.
{
  const { out, by, calls, prompts } = await runWf((l, prompt) => {
    if (l === 'merge') return merged([F('medium', 'a.py', true), F('medium', 'a.py', true), F('medium', 'a.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'missing'], [2, 'PROVEN', 'blank', '  \t'], [3, 'PROVEN', 'valid', '/p/run.sh', true, 'yes'])
    if (l === 'proof-check:1') { assert.match(prompt, /\*\*Proof:\*\* \/p\/run\.sh/); assert.doesNotMatch(prompt, /^1\. |^2\. /m); return res([3, 'UPHELD', 'ok']) }
    unexpected(l)
  })
  assert.ok(calls.includes('proof-check:1'))
  assert.deepEqual([out.verifyFailed, out.proofCheckFailed], [false, false])
  assert.deepEqual([by[1].bucket, by[1].verified], ['unverified', 'no (proven without a proof path)'])
  assert.deepEqual([by[2].bucket, by[2].verified], ['unverified', 'no (proven without a proof path)'])
  assert.deepEqual([by[3].bucket, by[3].verified], ['main', 'proven: valid (proof: /p/run.sh)'])
  assert.ok(prompts['proof-check:1'])
}

// Low and nit proofs skip the checker and stay proven; a medium one next to them is still checked
{
  const { out, by, calls } = await runWf((l, prompt) => {
    if (l === 'merge') return merged([F('low', 'a.py', true), F('nit', 'a.py', true), F('medium', 'a.py', true), F('low', 'b.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'one', '/p/1.sh', true, 'yes'], [2, 'PROVEN', 'two', '/p/2.sh', true, 'no'], [3, 'PROVEN', 'three', '/p/3.sh', true, 'yes'], [4, 'PROVEN', 'no path'])
    if (l === 'proof-check:1') { assert.match(prompt, /^3\. /m); assert.doesNotMatch(prompt, /^[124]\. /m); return res([3, 'REJECTED', 'mocks code']) }
    unexpected(l)
  })
  assert.ok(calls.includes('proof-check:1'))
  assert.equal(out.proofCheckFailed, false)
  assert.deepEqual([1, 2, 3, 4].map(n => [by[n].bucket, by[n].verified]), [
    ['main', 'proven: one (proof: /p/1.sh)'], ['preexisting', 'proven: two (proof: /p/2.sh)'],
    ['unverified', 'no (proof rejected: mocks code)'], ['unverified', 'no (proven without a proof path)']])
}

// C: second look and proof checker fail; a checker that skips a finding rejects it
{
  const { out, by } = await runWf((l) => {
    if (l === 'merge') return merged([F('critical', 'a.py', true), F('medium', 'a.py', true), F('medium', 'b.py', true)])
    if (l === 'verify:1') return res([1, 'REFUTED', 'nope'], [2, 'PROVEN', 'p', '/p.sh', true, 'yes'], [3, 'PROVEN', 'q', '/q.sh', true, 'yes'])
    if (l === 'second-look:1') return null
    if (l === 'proof-check:1') return res([3, 'UPHELD', 'ok'])
    unexpected(l)
  })
  assert.deepEqual([out.secondLookFailed, out.proofCheckFailed], [true, false])
  assert.deepEqual([by[1].bucket, by[1].verified], ['unverified', 'no (second look failed)'])
  assert.deepEqual([by[2].bucket, by[2].verified], ['unverified', 'no (proof rejected: checker gave no verdict)'])
  const d = await runWf((l) => {
    if (l === 'merge') return merged([F('medium', 'a.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'yes'])
    if (l === 'proof-check:1') return null
    unexpected(l)
  })
  assert.deepEqual([d.out.proofCheckFailed, d.by[1].bucket], [true, 'unverified'])
}

// D: a stage that throws falls back to UNVERIFIED and flags the verifier as failed
{
  const { out, by } = await runWf((l) => {
    if (l === 'merge') return merged([F('medium', 'a.py', true)])
    if (l === 'verify:1') return { results: 'garbage' }
    unexpected(l)
  })
  assert.deepEqual([out.verifyFailed, by[1].bucket, by[1].verified], [true, 'unverified', 'no (verifier failed)'])
}

// Missing review-* types fall back at once, so a one-off error still gets its retry
{
  const { by, tries } = await runWf((l, p, o, t) => {
    if (t === 1 && (l === 'merge' || l === 'verify:1')) throw new Error('529 overloaded')
    if (l === 'merge') return merged([F('medium', 'a.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'yes'])
    if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
    unexpected(l)
  }, baseArgs, false)
  assert.deepEqual(['review:context', 'merge', 'verify:1', 'proof-check:1'].map(l => tries[l]), [2, 2, 2, 2])
  assert.equal(by[1].bucket, 'main')
}

// Only a missing agent type switches at once: any other error gets one retry, not two
{
  const { out, tries } = await runWf((l) => {
    if (l === 'merge') return merged([F('medium', 'a.py', true)])
    if (l === 'verify:1') throw new Error('529 overloaded')
    unexpected(l)
  })
  assert.deepEqual([tries['verify:1'], out.verifyFailed], [2, true])
}

// general-purpose missing too: the switch must not call itself forever
{
  let n = 0
  const notFound = () => { throw new Error(++n > 50 ? 'call cap' : "agent type 'x' not found") }
  await assert.rejects(runWf(unexpected, baseArgs, true, notFound), /merge agent failed twice/)
  assert.ok(n <= 50, 'endless switch to general-purpose')
}

// A context reviewer that replies REVIEWER FAILED on the slim type is retried once; codex is not (a second paid run)
for (const [recovers, want] of [[true, 'NO FINDINGS'], [false, 'REVIEWER FAILED: no such tool']]) {
  const { tries, prompts } = await runWf(l => (l === 'merge' ? merged([]) : unexpected(l)), baseArgs, true, (l, t) => {
    if (l === 'review:context') return recovers && t === 2 ? 'NO FINDINGS' : 'REVIEWER FAILED: no such tool'
    if (l === 'review:codex') return 'REVIEWER FAILED: codex quota'
  })
  assert.deepEqual([tries['review:context'], tries['review:codex']], [2, 1])
  assert.ok(prompts.merge.includes(`reviewer: context\n${want}`))
  assert.ok(prompts.merge.includes('reviewer: codex\nREVIEWER FAILED: codex quota'))
}

// E: merge failing twice, and missing args, are rejected
{
  const { tries } = await runWf((l, p, o, t) => (l === 'merge' ? (t === 1 ? null : merged([])) : unexpected(l)))
  assert.equal(tries.merge, 2, 'merge is retried once')
}
await assert.rejects(runWf(l => (l === 'merge' ? null : unexpected(l))), /merge agent failed twice/)
await assert.rejects(runWf(unexpected, {}), /missing args/)
await assert.rejects(runWf(unexpected, { ...baseArgs, skillDir: undefined }), /missing args skillDir/)

// Model and effort by role. Only the boolean true moves the live tester to Opus
const OPUS = { model: 'opus', effort: 'medium' }, SONNET = { model: 'sonnet', effort: 'high' }
for (const [extra, live] of [[{}, SONNET], [{ liveUi: false }, SONNET], [{ liveUi: 'yes' }, SONNET], [{ liveUi: 1 }, SONNET], [{ liveUi: 'true' }, SONNET], [{ liveUi: true }, OPUS]]) {
  const want = { 'review:ocr': SONNET, 'review:code-review': SONNET, 'review:security': SONNET, 'review:live': live, 'review:context': OPUS, 'review:codex': SONNET,
    merge: OPUS, 'verify:1': SONNET, 'second-look:1': OPUS, 'proof-check:1': SONNET }
  // Every call fails once, so the general-purpose retry is checked; then again without the review-* types
  for (const [installed, early] of [[true, (l, t) => { if (t === 1) throw new Error('529 overloaded') }], [false]]) {
    const { out, pins } = await runWf(l => {
      if (l === 'merge') return merged([F('high', 'a.py', true)])
      if (l === 'verify:1') return res([1, 'UNVERIFIED', 'x'])
      if (l === 'second-look:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'yes'])
      if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
      unexpected(l)
    }, { ...baseArgs, ...extra }, installed, early)
    const pin = (label, p) => `${JSON.stringify(extra)} ${label} ${p?.model}/${p?.effort}`
    for (const p of pins) assert.equal(pin(p.label, p), pin(p.label, want[p.label]))
    assert.deepEqual([...new Set(pins.map(p => p.label))].sort(), Object.keys(want).sort())
    assert.deepEqual(out.reviewerModels, { ocr: SONNET, 'code-review': SONNET, security: SONNET, live, context: OPUS, codex: SONNET }, `reviewerModels ${JSON.stringify(extra)}`)
  }
}

// reviewerModels is what was dispatched: only the launched reviewers, whatever the merger claims
{
  const claim = { model: 'haiku', effort: 'low' }
  const { out } = await runWf(l => (l === 'merge' ? { ...merged([]), ...claim, reviewers: ['context', 'ocr'].map(key => ({ key, status: 'ok', ...claim })), reviewerModels: { context: claim, ocr: claim } } : unexpected(l)),
    { ...baseArgs, liveUi: true, reviewers: ['context', 'live'].map(key => ({ key, prompt: key })) })
  assert.deepEqual(out.reviewerModels, { context: OPUS, live: OPUS })
}

// ---- scripts/contributions.py, run as a subprocess on synthetic input only
const CLI = fileURLToPath(new URL('../scripts/contributions.py', import.meta.url))
assert.ok(existsSync(CLI), 'contributions.py is missing')

let py = 'python3'
const uvEnv = { ...process.env }
delete uvEnv.VIRTUAL_ENV
delete uvEnv.CONDA_PREFIX
try { py = execFileSync('uv', ['python', 'find', '--system', '--no-config', '--no-project', '>=3.11'], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], env: uvEnv }).trim() } catch {}
const T = realpathSync(mkdtempSync(join(tmpdir(), 'contributions-test-'))) // left behind: nothing here deletes recursively
const HOME = join(T, 'home')
const CANARY = 'CANARY-zq7' // stands for any raw input value: it must never come out again
// Would change the decision and malformed counts below if the CLI went looking for a log on its own
mkdirSync(join(HOME, '.claude'), { recursive: true })
writeFileSync(join(HOME, '.claude', 'review-log.jsonl'), '{"sources":["ocr"],"mode":"fix","decision":"applied"}\n'.repeat(40) + 'not json\n')

const env = { HOME, PATH: process.env.PATH }
const checked = (r, what) => {
  assert.ok(!(r.stdout + r.stderr).includes(CANARY), `${what} printed a raw input value`)
  assert.doesNotMatch(r.stderr, /Traceback/, what)
  return r
}
const cli = (args, input = '') => checked(spawnSync(py, [CLI, ...args], { input, env, cwd: T, encoding: 'utf8', timeout: 30000 }), args.join(' '))
const dir = () => mkdtempSync(join(T, 'd-'))
let files = 0
const put = (content, encoding) => { const p = join(T, `f${++files}`); writeFileSync(p, content, encoding); return p }
const jsonl = rows => put(rows.map(r => JSON.stringify(r) + '\n').join(''))
const record = (input, d = dir()) => {
  const r = cli(['record', '--dir', d], JSON.stringify(input))
  assert.equal(r.status, 0, r.stderr)
  const [, id, path] = r.stdout.match(/^Run ID: ([0-9a-f]{32})\nRun record: (.+)\n$/) || assert.fail(`record output: ${r.stdout}`)
  assert.equal(path, join(d, `review-${id}.json`))
  return { id, path, data: JSON.parse(readFileSync(path, 'utf8')) }
}
const report = (runs = [], decisions) => {
  const r = cli(['report', ...(decisions ? ['--decisions', decisions] : []), ...(runs.length ? ['--runs', ...runs] : [])])
  assert.equal(r.status, 0, r.stderr)
  return r.stdout
}

// Report readers: summary lines and pipe tables, by name
const summary = (text, want, msg) => assert.deepEqual(Object.fromEntries(Object.keys(want).map(name => {
  const v = text.match(new RegExp(`^${name.replace(/[()]/g, '\\$&')}: (.+)$`, 'm'))?.[1]
  return [name, v === undefined || v === 'unknown' ? v : Number(v)]
})), want, msg)
const tables = text => (text.match(/(?:^\|.*\n?)+/gm) || []).map(t => {
  const [head, , ...rows] = t.trim().split('\n').map(l => l.split('|').slice(1, -1).map(c => c.trim()))
  return rows.map(r => Object.fromEntries(head.map((h, i) => [h, r[i]])))
})
const blocks = text => text.split(/^(?=## (?:Primary|Later round|Unknown phase|Decision|Linked))/m).filter(b => b.startsWith('## '))
const cohorts = text => blocks(text).flatMap(b => {
  const m = b.match(/^## (Primary|Later round|Unknown phase) · (\S+) · (\S+) · panel (.*?)( \(partial\))?\n/)
  if (!m) return []
  // A table is found by a column only it has; a row by its first cell
  const row = column => key => tables(b).find(t => t[0] && column in t[0])?.find(r => Object.values(r)[0] === key) || assert.fail(`no ${column} row for ${key} in ${b}`)
  return [{ name: `${m[1]} · ${m[2]} · ${m[3]}`, panel: m[4].split('+').sort().join('+'), partial: !!m[5],
    runs: Number(b.match(/^Runs: (\d+)$/m)?.[1]), reviewer: row('Attempted'), severity: row('Merged'), unique: row('critical') }]
})
const counts = (row, want) => assert.deepEqual(Object.fromEntries(Object.keys(want).map(c => [c, Number(row[c])])), want, Object.values(row).join('|'))
const measured = cell => {
  const [, sum, n, of] = cell.match(/^(unknown|[\d.]+) \((\d+)\/(\d+)\)$/) || assert.fail(`runtime or cost cell: ${cell}`)
  return [sum === 'unknown' ? sum : Number(sum), Number(n), Number(of)]
}
// Rows of one decision table as "cell|cell|...". The bins for a missing or unrecognised severity are folded into "?"
const decided = (text, heading) => tables(blocks(text).find(b => b.startsWith(`## ${heading}\n`)) || '').flat().filter(r => r.Count !== '0')
  .map(r => Object.entries(r).map(([k, v]) => k === 'Severity' ? v.replace(/^(missing|other|unknown)$/, '?') : v).join('|')).sort()
const [HISTORY, LINKED, BY_REVIEWER] = ['Decisions in history (not linked)', 'Decisions linked to findings', 'Linked decisions by reviewer']
const total = (text, heading) => decided(text, heading).reduce((n, r) => n + Number(r.split('|').at(-1)), 0)
const coverage = (text, field) => tables(blocks(text).find(b => b.startsWith('## Decision log coverage\n')) || '').flat().find(r => r.Field === field) || assert.fail(`no coverage row ${field}`)

const SIX = ['ocr', 'code-review', 'security', 'context', 'live', 'codex']
const states = (over = {}) => ({ ...Object.fromEntries(SIX.map(k => [k, { state: 'ok' }])), ...over }) // undefined = left out
const finding = (id, over = {}) => ({ id, number: id, raised_by: ['context'], severity: 'high', bucket: 'main', verdict: 'PROVEN', regression: 'yes', ...over })
const input = (over = {}) => ({ caller: 'standalone', phase: 'initial', round: 1, route: 'full', reviewers: states(), verify_failed: false, proof_check_failed: false, second_look_failed: false, semgrep: 'ok', findings: [], ...over })
const ref = (run, number) => ({ run_id: run.id, number })
const decision = (refs, verdict, over = {}) => ({ sources: ['context'], severity: 'high', verified: 'confirmed', mode: 'fix', decision: verdict, ...(refs ? { review_refs: refs } : {}), ...over })

// History only: exact coverage, no invented runs or uniques, no raw values, input untouched
{
  const raw = { repo: CANARY, target: CANARY, title: CANARY, reason: CANARY, category: CANARY }
  const row = (over) => JSON.stringify({ ...raw, ...over })
  const address = (id, verdict, date = '2020-01-01') => row({ date, repo: CANARY + date, mode: 'address', decision: verdict, severity: 'high', decision_id: id.repeat(64) })
  const lines = [
    row({ sources: ['context', 'code-review'], severity: 'high', verified: 'confirmed', mode: 'fix', decision: 'applied' }),
    row({ sources: ['context', 'context'], severity: 'medium', verified: 'live', mode: 'fix', decision: 'applied' }), // still not a verified unique
    row({ sources: ['ocr'], severity: 'low', verified: 'unverified', mode: 'draft', decision: 'rejected' }),
    row({ source: 'full-review:security', severity: 'medium', decision: 'fix' }),
    row({ sources: ['full-review/context'], severity: 'nit', mode: 'fix', decision: 'pushed back' }),
    row({ sources: [`pr:${CANARY}`], severity: 'low', verified: 'none', mode: 'fix', decision: 'deferred' }),
    row({ sources: ['code-review'], severity: 'low', mode: 'ship', decision: 'deferred' }), // late standalone review
    row({ sources: ['ocr'], severity: 'medium', mode: 'ship', via: 'auto', decision: 'applied' }),
    address('a', 'applied'), address('a', 'applied', '2020-01-02'), // a retry
    address('b', 'applied'), address('b', 'rejected'), // a conflict
    `{"mode":"fix","decision":"applied","title":"\xff"}`, // not UTF-8
    `{not json ${CANARY}`,
    `["${CANARY}"]`,
    '',
    `{"mode":"fix","decision":"applied","title":"${CANARY}`, // truncated, no newline
  ]
  const path = put(lines.join('\n'), 'latin1')
  const before = readFileSync(path)
  const out = report([], path)
  assert.deepEqual(readFileSync(path), before, 'report changed its input')
  summary(out, { 'Decision rows': 16, 'Usable decisions': 9, 'Malformed records': 4, 'Replayed decisions': 1, Conflicts: 1,
    Runs: 'unknown', 'Merged findings': 'unknown', Verified: 'unknown', 'Unique verified': 'unknown', 'Shared verified': 'unknown' })
  assert.deepEqual(decided(out, HISTORY), [
    'address|applied|high|1', 'draft|rejected|low|1', 'fix|applied|high|1', 'fix|applied|medium|1', 'fix|deferred|low|1',
    'fix|pushed back|nit|1', 'missing|applied (legacy fix)|medium|1', 'ship|applied (auto)|medium|1', 'ship|deferred|low|1'])
  assert.deepEqual([decided(out, LINKED), decided(out, BY_REVIEWER), cohorts(out)], [[], [], []])
  assert.equal(coverage(out, 'sources')['Rows with it'], '8')
  assert.equal(coverage(out, 'verified')['Rows with it'], '4')
  for (const field of ['participation', 'run and finding link', 'runtime', 'cost']) counts(coverage(out, field), { 'Rows with it': 0, 'Usable rows': 0 })
  assert.match(out, /included/i) // the note on what applied and rejected mean in draft mode
  assert.match(out, /dropped/i)

  // Missing fields and unknown strings stay in their own bins
  const odd = report([], jsonl([{ mode: 'fix', decision: 'rejected' }, {},
    { sources: [CANARY], verified: CANARY, severity: CANARY, mode: CANARY, decision: CANARY, via: CANARY, [CANARY]: 1 },
    { sources: ['live'], severity: 'high', mode: 'ship', via: 'asked', decision: 'applied' }]))
  assert.deepEqual(decided(odd, HISTORY), ['fix|rejected|?|1', 'missing|missing|?|1', 'other|other|?|1', 'ship|applied (asked)|high|1'])
  summary(odd, { 'Decision rows': 4, 'Malformed records': 0 })

  const empty = report([], put(''))
  assert.match(empty, /Empty sample/)
  summary(empty, { 'Decision rows': 0, 'Usable decisions': 0, 'Malformed records': 0 })
  for (const [args, status] of [[[], 2], [['report'], 2], [['report', '--decisions', join(T, 'nope')], 1], [['report', '--decisions', T], 1], [['report', '--runs', join(T, 'nope')], 1]]) {
    assert.equal(cli(args).status, status, args.join(' '))
  }
}

// The spec's worked fixture, then the join: apply the shared finding, reject the unique one
{
  const run = record(input({
    reviewers: states({ ocr: { state: 'skipped', reason: 'small-diff' }, codex: { state: 'skipped', reason: 'not-installed' }, security: { state: 'failed' } }),
    findings: [
      finding(1, { raised_by: ['context', 'code-review'] }),
      finding(2, { raised_by: ['code-review'], severity: 'medium' }),
      finding(3, { number: null, severity: 'low', bucket: 'dropped', verdict: 'REFUTED', regression: 'unknown' }),
      finding(4, { number: 3, raised_by: ['code-review'], severity: 'low', bucket: 'unverified', verdict: 'UNVERIFIED', regression: 'unknown' }),
    ],
  }))
  const totals = { Runs: 1, 'Incomplete runs': 1, 'Unattributed findings': 0, 'Merged findings': 4, Verified: 2, Proven: 2, 'Confirmed (non-behavioral)': 0,
    'Shared verified': 1, 'Unique verified': 1, Refuted: 1, Unresolved: 1, 'Pre-existing': 0, 'Malformed records': 0, Conflicts: 0 }
  const check = out => {
    summary(out, totals)
    const [c, ...more] = cohorts(out)
    assert.deepEqual([more.length, c.name, c.panel, c.partial, c.runs], [0, 'Primary · standalone · full', 'code-review+context+live+security', true, 1])
    const none = { Reported: 0, Shared: 0, 'Shared verified': 0, 'Unique verified': 0, Refuted: 0, Unresolved: 0, 'Pre-existing': 0 }
    const did = (Attempted, Completed, Skipped, Failed) => ({ Attempted, Completed, Notes: 0, Skipped, Failed, Unknown: 0, 'Not observed': 0 })
    for (const [key, want] of [
      ['ocr', { ...did(0, 0, 1, 0), ...none }], ['codex', { ...did(0, 0, 1, 0), ...none }],
      ['security', { ...did(1, 0, 0, 1), ...none }], ['live', { ...did(1, 1, 0, 0), ...none }],
      ['context', { ...did(1, 1, 0, 0), ...none, Reported: 2, Shared: 1, 'Shared verified': 1, Refuted: 1 }],
      ['code-review', { ...did(1, 1, 0, 0), ...none, Reported: 3, Shared: 1, 'Shared verified': 1, 'Unique verified': 1, Unresolved: 1 }],
    ]) {
      counts(c.reviewer(key), want)
      for (const column of ['Reviewer runtime (s)', 'Reviewer cost (USD)']) assert.deepEqual(measured(c.reviewer(key)[column]), ['unknown', 0, want.Attempted], `${key} ${column}`)
    }
    for (const [severity, Merged, Verified, unique, Refuted, Unresolved] of [['high', 1, 1, 0, 0, 0], ['medium', 1, 1, 1, 0, 0], ['low', 2, 0, 0, 1, 1]]) {
      counts(c.severity(severity), { Merged, Verified, 'Unique verified': unique, Refuted, Unresolved, 'Pre-existing': 0 })
    }
    counts(c.unique('code-review'), { critical: 0, high: 0, medium: 1, low: 0, nit: 0, unknown: 0 })
  }
  const alone = report([run.path])
  check(alone)
  summary(alone, { 'Decision rows': 'unknown', 'Usable decisions': 'unknown', 'Unlinked decisions': 'unknown' })
  const out = report([run.path], jsonl([decision([ref(run, 1)], 'applied'), decision([ref(run, 2)], 'rejected', { sources: ['code-review'], severity: 'medium' })]))
  check(out) // a rejection leaves the verified counts alone
  summary(out, { 'Decision rows': 2, 'Usable decisions': 2, 'Unlinked decisions': 0, 'Replayed decisions': 0 })
  assert.deepEqual(decided(out, LINKED), ['fix|applied|high|1', 'fix|rejected|medium|1'])
  assert.deepEqual(decided(out, BY_REVIEWER), ['code-review|fix|applied|1', 'code-review|fix|rejected|1', 'context|fix|applied|1'])
  assert.deepEqual(decided(out, HISTORY), [])
  counts(coverage(out, 'run and finding link'), { 'Rows with it': 2, 'Usable rows': 2 })
}

// One finding at a time: who gets credit, and which bucket counts as what
{
  const reviewers = states({ security: { state: 'failed' }, ocr: { state: 'skipped', reason: 'other' }, codex: undefined })
  const unattributed = { 'Unattributed findings': 1, 'Unique verified': 0, 'Shared verified': 0, Verified: 1 }
  const unresolved = { Unresolved: 1, Verified: 0, Proven: 0, 'Confirmed (non-behavioral)': 0, 'Unique verified': 0, Refuted: 0 }
  for (const [name, over, want] of [
    ['same source twice', { raised_by: ['context', 'context'] }, { 'Unique verified': 1, 'Shared verified': 0, 'Unattributed findings': 0 }],
    ['unknown reporter beside a known one', { raised_by: ['context', CANARY] }, unattributed],
    ['failed reporter only', { raised_by: ['security'] }, unattributed],
    ['failed reporter beside a completed one', { raised_by: ['security', 'context'] }, unattributed],
    ['skipped reporter', { raised_by: ['ocr'] }, unattributed],
    ['unobserved reporter', { raised_by: ['codex'] }, unattributed],
    ['no reporter', { raised_by: [] }, unattributed],
    ['rejected proof despite PROVEN', { bucket: 'unverified' }, unresolved],
    ['behavioral CONFIRMED', { bucket: 'unverified', verdict: 'CONFIRMED' }, unresolved],
    ['not reproduced', { bucket: 'unverified', verdict: 'NOT REPRODUCED' }, unresolved],
    ['non-behavioral CONFIRMED', { verdict: 'CONFIRMED', regression: 'unknown' }, { Verified: 1, Proven: 0, 'Confirmed (non-behavioral)': 1, 'Unique verified': 1, Unresolved: 0 }],
    ['pre-existing', { bucket: 'preexisting', regression: 'no' }, { 'Pre-existing': 1, Verified: 0, 'Unique verified': 0, Unresolved: 0 }],
    ['refuted', { number: null, bucket: 'dropped', verdict: 'REFUTED' }, { Refuted: 1, Verified: 0, 'Unique verified': 0, Unresolved: 0 }],
  ]) summary(report([record(input({ reviewers, findings: [finding(1, over)] })).path]), { 'Merged findings': 1, ...want }, name)

  // Reviewer states. Zero findings is a real run; a skip alone does not make it incomplete, a missing result does
  for (const [entry, Attempted, Completed, Notes, Skipped, Failed, Unknown, unobserved, incomplete] of [
    [{ state: 'ok' }, 1, 1, 0, 0, 0, 0, 0, 0], [{ state: 'note' }, 1, 1, 1, 0, 0, 0, 0, 0], [{ state: 'failed' }, 1, 0, 0, 0, 1, 0, 0, 1],
    [{ state: 'launched' }, 1, 0, 0, 0, 0, 1, 0, 1], [{ state: 'skipped', reason: 'untrusted-pr' }, 0, 0, 0, 1, 0, 0, 0, 0], [undefined, 0, 0, 0, 0, 0, 0, 1, 1],
  ]) {
    const run = record(input({ reviewers: states({ ocr: entry }) }))
    assert.equal(run.data.reviewers.ocr.state, entry?.state ?? 'unobserved')
    const out = report([run.path])
    summary(out, { Runs: 1, 'Incomplete runs': incomplete, 'Merged findings': 0, Verified: 0, 'Unique verified': 0 }, entry?.state)
    assert.equal(cohorts(out)[0].partial, !!incomplete, entry?.state)
    counts(cohorts(out)[0].reviewer('ocr'), { Attempted, Completed, Notes, Skipped, Failed, Unknown, 'Not observed': unobserved, Reported: 0 })
  }
  for (const [over, incomplete] of [[{ verify_failed: true }, 1], [{ proof_check_failed: true }, 1], [{ second_look_failed: true }, 1], [{ semgrep: 'failed' }, 1], [{ semgrep: 'skipped' }, 0], [{ semgrep: 'unknown' }, 0]]) {
    summary(report([record(input(over)).path]), { 'Incomplete runs': incomplete }, JSON.stringify(over))
  }

  // Security without its Semgrep scan is shown, but only when security ran
  const scan = over => report([record(input({ semgrep: 'skipped', ...over })).path])
  summary(scan({}), { 'Security ran without Semgrep': 1, 'Incomplete runs': 0 })
  summary(scan({ reviewers: states({ security: { state: 'skipped', reason: 'fix-round' } }) }), { 'Security ran without Semgrep': undefined })
  for (const state of ['failed', 'launched']) summary(scan({ reviewers: states({ security: { state } }) }), { 'Security ran without Semgrep': undefined }, state)

  // A reviewer with no known result earns no credit, and a fix round is a later round
  summary(report([record(input({ reviewers: states({ context: { state: 'launched' } }), findings: [finding(1)] })).path]), { 'Unattributed findings': 1, 'Unique verified': 0 })
  assert.match(cohorts(report([record(input({ caller: 'ship', phase: 'fix' })).path]))[0].name, /^Later round/)

  // Left out optional fields get their fixed defaults
  const bare = record({ reviewers: { context: { state: 'ok' } }, findings: [{ id: 1, raised_by: ['context'], bucket: 'unverified', verdict: 'UNVERIFIED' }] })
  const { version, caller, phase, route, semgrep, verify_failed, proof_check_failed, second_look_failed } = bare.data
  assert.deepEqual([version, caller, phase, route, semgrep, verify_failed, proof_check_failed, second_look_failed], [1, 'other', 'unknown', 'unknown', 'unknown', false, false, false])
  assert.deepEqual([bare.data.findings[0].severity, bare.data.findings[0].regression, bare.data.findings[0].number ?? null], ['unknown', 'unknown', null])
  assert.equal(cohorts(report([bare.path]))[0].name, 'Unknown phase · other · unknown')
}

// Cohorts, measured runtime and cost, recycled numbers, and a triage merge across reports
{
  const a = record(input({ reviewers: states({ context: { state: 'ok', duration_s: 12.5, cost_usd: 0.5 }, 'code-review': { state: 'ok', duration_s: 0 } }), findings: [finding(1), finding(2, { raised_by: ['live'] })] }))
  const a2 = record(input())
  const b = record(input({ caller: 'ship', phase: 'follow-up', round: 2, findings: [finding(1, { raised_by: ['code-review'], severity: 'medium' })] }))
  const c = record(input({ route: 'small-docs' }))
  const partial = record(input({ reviewers: states({ security: { state: 'failed' } }) }))
  const out = report([a, a2, b, c, partial].map(r => r.path))
  summary(out, { Runs: 5, 'Incomplete runs': 1, 'Merged findings': 3 })
  const all = cohorts(out)
  assert.deepEqual(all.map(x => `${x.name}${x.partial ? ' (partial)' : ''} ${x.runs}`).sort(), [
    'Later round · ship · full 1', 'Primary · standalone · full (partial) 1', 'Primary · standalone · full 2', 'Primary · standalone · small-docs 1'])
  const main = all.find(x => x.name === 'Primary · standalone · full' && !x.partial)
  assert.deepEqual(measured(main.reviewer('context')['Reviewer runtime (s)']), [12.5, 1, 2])
  assert.deepEqual(measured(main.reviewer('context')['Reviewer cost (USD)']), [0.5, 1, 2])
  assert.deepEqual(measured(main.reviewer('code-review')['Reviewer runtime (s)']), [0, 1, 2])
  assert.deepEqual(measured(main.reviewer('code-review')['Reviewer cost (USD)']), ['unknown', 0, 2])

  const runs = [a.path, b.path]
  const own = report(runs, jsonl([decision([ref(a, 1)], 'applied', { mode: 'ship' }), decision([ref(b, 1)], 'rejected', { mode: 'ship', severity: 'medium' })]))
  assert.deepEqual(decided(own, LINKED), ['ship|applied|high|1', 'ship|rejected|medium|1'])
  assert.deepEqual(decided(own, BY_REVIEWER), ['code-review|ship|rejected|1', 'context|ship|applied|1'])
  summary(own, { Conflicts: 0, 'Unlinked decisions': 0 })

  const merge = report(runs, jsonl([decision([ref(a, 1), ref(a, 2), ref(b, 1)], 'applied')]))
  assert.equal(total(merge, LINKED), 1, 'a merged decision counts once overall')
  assert.deepEqual(decided(merge, BY_REVIEWER), ['code-review|fix|applied|1', 'context|fix|applied|1', 'live|fix|applied|1'])
  assert.deepEqual(decided(merge, HISTORY), [])

  const twice = report(runs, jsonl([decision([ref(a, 1), ref(b, 1)], 'applied'), decision([ref(b, 1), ref(a, 1)], 'applied', { date: '2020-01-02', title: CANARY })]))
  summary(twice, { 'Replayed decisions': 1, Conflicts: 0 })
  assert.deepEqual([total(twice, LINKED), total(twice, HISTORY)], [1, 0])

  const clash = report(runs, jsonl([decision([ref(a, 1)], 'applied'), decision([ref(a, 1)], 'rejected')]))
  summary(clash, { Conflicts: 1, 'Verified': 3 })
  assert.deepEqual([total(clash, LINKED), total(clash, HISTORY), total(clash, BY_REVIEWER)], [0, 0, 0])

  // Deferred in one mode and applied in a later one is no conflict; a conflict inside one mode leaves the other alone
  const later = [decision([ref(a, 1)], 'deferred', { mode: 'ship' }), decision([ref(a, 1)], 'applied')]
  const steps = report(runs, jsonl(later))
  summary(steps, { Conflicts: 0 })
  assert.deepEqual(decided(steps, LINKED), ['fix|applied|high|1', 'ship|deferred|high|1'])
  for (const other of [decision([ref(a, 1)], 'applied', { mode: 'ship' }), decision([ref(a, 1)], 'deferred', { mode: 'ship', severity: 'low' })]) {
    const mixed = report(runs, jsonl([...later, other]))
    summary(mixed, { Conflicts: 1, 'Linked decisions left out because of a conflict': 2 })
    assert.deepEqual(decided(mixed, LINKED), ['fix|applied|high|1'])
  }

  // A finding in conflict in two modes is one conflict
  const both = report(runs, jsonl([...later, decision([ref(a, 1)], 'applied', { mode: 'ship' }), decision([ref(a, 1)], 'deferred')]))
  summary(both, { Conflicts: 1, 'Linked decisions left out because of a conflict': 4 })
  // A missing or unrecognised mode could be any mode, so it is compared with all of them; the same outcome is no conflict
  for (const mode of [undefined, null, 7, 'Fix']) {
    const vague = verdict => report(runs, jsonl([decision([ref(a, 1)], 'applied'), decision([ref(a, 1)], verdict, { mode }), decision([ref(b, 1)], 'applied', { severity: 'medium' })]))
    summary(vague('rejected'), { Conflicts: 1, 'Linked decisions left out because of a conflict': 2 }, String(mode))
    assert.deepEqual(decided(vague('rejected'), LINKED), ['fix|applied|medium|1'], String(mode))
    summary(vague('applied'), { Conflicts: 0 }, String(mode))
    assert.equal(total(vague('applied'), LINKED), 3, String(mode))
  }

  const lost = report(runs, jsonl([decision([ref(a, 99)], 'applied'), decision([{ run_id: 'f'.repeat(32), number: 1 }], 'applied'),
    decision([ref(a, 1), ref(a, 99)], 'applied'), decision(null, 'applied')]))
  summary(lost, { 'Unlinked decisions': 4, 'Unresolved references': 3, Conflicts: 0 })
  assert.deepEqual([total(lost, LINKED), total(lost, HISTORY), total(lost, BY_REVIEWER)], [0, 4, 0])
  counts(coverage(lost, 'run and finding link'), { 'Rows with it': 3, 'Usable rows': 0 })

  // Numbers are the displayed ones, not the ids: here the two are swapped
  const s = record(input({ findings: [finding(1, { number: 2 }), finding(2, { number: 1, raised_by: ['code-review'], severity: 'medium' })] }))
  const swapped = report([s.path], jsonl([decision([ref(s, 1)], 'applied', { severity: 'medium' }), decision([ref(s, 2)], 'rejected')]))
  assert.deepEqual(decided(swapped, BY_REVIEWER), ['code-review|fix|applied|1', 'context|fix|rejected|1'])
}

// Replayed, conflicting and malformed run files
{
  const a = record(input({ findings: [finding(1, { number: null })] }))
  const b = record(input({ findings: [finding(1), finding(2)] }))
  const text = readFileSync(a.path, 'utf8')
  for (const copy of [a.path, put(text)]) summary(report([a.path, copy]), { Runs: 1, 'Replayed runs': 1, Conflicts: 0, 'Merged findings': 1 })
  const changed = put(JSON.stringify({ ...a.data, route: 'small-docs' }))
  summary(report([a.path, changed, b.path]), { Runs: 1, Conflicts: 1, 'Merged findings': 2 })

  const [f] = a.data.findings
  summary(report([put(JSON.stringify({ ...a.data, findings: [f, f] }))]), { 'Merged findings': 1, Conflicts: 0 })
  summary(report([put(JSON.stringify({ ...a.data, findings: [f, { ...f, severity: 'low' }, { ...f, id: 2 }] }))]), { 'Merged findings': 1, Conflicts: 1 })

  const { version, ...unversioned } = a.data
  const bad = [put(`{${CANARY}`), put('["x"]'), put('{"title":"\xff"}', 'latin1'),
    ...[unversioned, { ...a.data, version: 2 }, { ...a.data, run_id: CANARY }, { ...a.data, caller: CANARY },
      { ...a.data, findings: [{ ...f, bucket: 'dropped' }] }].map(d => put(JSON.stringify(d)))]
  summary(report([b.path, ...bad]), { Runs: 1, 'Malformed records': 8, 'Merged findings': 2 })
  summary(report([b.path, ...bad], put('nope\n')), { 'Malformed records': 9 })
  // Unrecognised fields in a record are ignored, not printed
  summary(report([put(JSON.stringify({ ...a.data, [CANARY]: CANARY, findings: [{ ...f, title: CANARY }] }))]), { Runs: 1, 'Malformed records': 0 })
}

// record: redaction, private permissions, exclusive create, unsafe directories, bad input
{
  const extra = { repo: CANARY, target: CANARY, prompt: CANARY, [CANARY]: CANARY }
  const umask = process.umask(0)
  let run
  try {
    run = record(input({ ...extra, reviewers: states({ context: { state: 'ok', detail: CANARY, error: CANARY } }),
      findings: [{ ...finding(1, { raised_by: ['context', 'context', CANARY, CANARY + '2'] }), ...extra, path: CANARY, title: CANARY, proof: CANARY }] }))
  } finally { process.umask(umask) }
  assert.equal(statSync(run.path).mode & 0o777, 0o600)
  const masked = dir()
  process.umask(0o477)
  try { assert.equal(statSync(record(input(), masked).path).mode & 0o777, 0o600) } finally { process.umask(umask) }
  assert.ok(!readFileSync(run.path, 'utf8').includes(CANARY), 'record stored a raw input value')
  assert.deepEqual([...run.data.findings[0].raised_by].sort(), ['context', 'unknown'])
  assert.equal(run.data.run_id, run.id)
  report([run.path])
  assert.notEqual(record(input()).id, record(input()).id, 'run IDs are random')

  const id = 'ab'.repeat(16), name = `review-${id}.json`, d = dir()
  const first = record(input({ run_id: id }), d)
  const bytes = readFileSync(first.path)
  assert.equal(record(input({ run_id: id }), d).path, first.path, 'a resumed run replays quietly')
  assert.equal(cli(['record', '--dir', d], JSON.stringify(input({ run_id: id, route: 'small-docs' }))).status, 1)
  assert.deepEqual(readFileSync(first.path), bytes)

  const refused = (target, label, body = input({ run_id: id })) => {
    const r = cli(['record', '--dir', target], typeof body === 'string' ? body : JSON.stringify(body))
    assert.equal(r.status, 1, `${label}: ${r.stdout}${r.stderr}`)
    assert.ok(r.stderr.trim(), `${label}: no error message`)
  }
  const planted = dir()
  writeFileSync(join(planted, name), CANARY)
  refused(planted, 'file already there')
  assert.equal(readFileSync(join(planted, name), 'utf8'), CANARY)
  const linked = dir()
  symlinkSync(join(T, 'victim'), join(linked, name))
  refused(linked, 'symlink at the record path')
  assert.ok(!existsSync(join(T, 'victim')))

  const real = dir(), link = join(T, 'link'), open = dir(), sticky = dir()
  symlinkSync(real, link)
  chmodSync(open, 0o777)
  chmodSync(sticky, 0o1777)
  for (const [target, label] of [[link, 'symlink dir'], [open, 'world-writable dir'], [sticky, 'sticky world-writable dir'], [join(T, 'nope'), 'missing dir'], [put(''), 'dir is a file']]) refused(target, label)
  for (const target of [real, open, sticky]) assert.deepEqual(readdirSync(target), [])
  assert.ok(!existsSync(join(T, 'nope')))

  // A write that fails after the file exists (file size limit 0) leaves nothing behind
  const full = dir()
  const r = checked(spawnSync('sh', ['-c', 'ulimit -f 0; exec "$@"', 'sh', py, CLI, 'record', '--dir', full], { input: JSON.stringify(input()), env, cwd: T, encoding: 'utf8', timeout: 30000 }), 'record on a full disk')
  assert.equal(r.status, 1, r.stderr)
  assert.deepEqual(readdirSync(full), [])

  const one = over => input({ findings: [finding(1, over)] })
  const reviewer = entry => input({ reviewers: states({ context: entry }) })
  const bad = dir()
  for (const [label, body] of [
    ['not JSON', `{${CANARY}`], ['not an object', `["${CANARY}"]`],
    ['caller', input({ caller: CANARY })], ['phase', input({ phase: CANARY })], ['route', input({ route: CANARY })], ['semgrep', input({ semgrep: CANARY })],
    ['run_id', input({ run_id: CANARY })], ['run_id path', input({ run_id: '../x' })], ['run_id too long', input({ run_id: 'a'.repeat(32) + 'zz' })], ['run_id case', input({ run_id: 'AB'.repeat(16) })],
    ['round 0', input({ round: 0 })], ['round bool', input({ round: true })],
    ['state', reviewer({ state: CANARY })], ['reason', reviewer({ state: 'skipped', reason: CANARY })],
    ['duration < 0', reviewer({ state: 'ok', duration_s: -1 })], ['cost bool', reviewer({ state: 'ok', cost_usd: true })], ['cost string', reviewer({ state: 'ok', cost_usd: CANARY })],
    ['duration NaN', JSON.stringify(reviewer({ state: 'ok', duration_s: 7777 })).replace('7777', 'NaN')], ['cost infinite', JSON.stringify(reviewer({ state: 'ok', cost_usd: 7777 })).replace('7777', '1e999')],
    ['severity', one({ severity: CANARY })], ['bucket', one({ bucket: CANARY })], ['verdict', one({ verdict: CANARY })], ['regression', one({ regression: CANARY })],
    ['number 0', one({ number: 0 })], ['number string', one({ number: CANARY })], ['raised_by not a list', one({ raised_by: CANARY })], ['raised_by item', one({ raised_by: [1] })],
    ['duplicate id', input({ findings: [finding(1), finding(1, { number: 2 })] })], ['duplicate number', input({ findings: [finding(1), finding(2, { number: 1 })] })],
    // Contradictions between bucket, verdict, regression and number
    ['main but regression no', one({ regression: 'no' })], ['main but UNVERIFIED', one({ verdict: 'UNVERIFIED' })], ['main but NOT REPRODUCED', one({ verdict: 'NOT REPRODUCED' })], ['main but REFUTED', one({ verdict: 'REFUTED' })],
    ['preexisting but regression yes', one({ bucket: 'preexisting' })], ['preexisting but regression unknown', one({ bucket: 'preexisting', regression: 'unknown' })], ['preexisting but CONFIRMED', one({ bucket: 'preexisting', verdict: 'CONFIRMED', regression: 'no' })],
    ['dropped but PROVEN', one({ bucket: 'dropped', number: null })], ['dropped with a number', one({ bucket: 'dropped', verdict: 'REFUTED' })], ['REFUTED but unverified', one({ bucket: 'unverified', verdict: 'REFUTED' })],
  ]) {
    refused(bad, label, body)
    assert.deepEqual(readdirSync(bad), [], label)
  }
}

// End to end: a real workflow result, mapped as the skill's parent would, captured, joined and reported
{
  const file = (severity, path, raisedBy) => ({ ...F(severity, path, true, raisedBy), title: CANARY, problem: CANARY })
  const { out, tries } = await runWf(l => {
    if (l === 'merge') return { ...merged([file('medium', 'a.py', ['context']), file('critical', 'b.py', ['context', 'code-review']), file('high', 'c.py', ['code-review']), file('low', 'd.py', ['context']), file('high', 'e.py', ['live'])]),
      reviewers: [{ key: 'context', status: 'ok' }, { key: 'code-review', status: 'note', detail: CANARY }, { key: 'security', status: 'failed', detail: CANARY }, { key: 'live', status: 'ok' }],
      semgrepSuppressed: [`semgrep · ${CANARY}:1 · rule: ${CANARY}`] }
    if (l === 'verify:1') return res([1, 'PROVEN', CANARY, '/p/1.sh', true, 'yes'], [2, 'PROVEN', 'p', '/p/2.sh', true, 'yes'], [3, 'REFUTED', 'nope'], [4, 'REFUTED', 'nah'], [5, 'NOT REPRODUCED', 'passed', '/p/5.sh'])
    if (l === 'second-look:1') return res([3, 'PROVEN', 'real', '/p/3.sh', true, 'yes'], [5, 'NOT REPRODUCED', 'passed', '/p/5.sh'])
    if (l === 'proof-check:1') return res([1, 'REJECTED', 'mocks code'], [2, 'UPHELD', 'ok'], [3, 'UPHELD', 'ok'])
    unexpected(l)
  }, { ...baseArgs, reviewers: ['context', 'code-review', 'security', 'live'].map(key => ({ key, prompt: key })) }, true, l => {
    if (l === 'review:security') throw new Error('boom')
    if (l === 'review:live') return 'NO FINDINGS'
  })
  assert.deepEqual([tries['review:context'], tries['review:security'], tries['proof-check:1']], [2, 2, 2])

  // report-format numbering: main, not caused by this change, unverified; each by severity, then file. Dropped get none
  const rank = f => [['main', 'preexisting', 'unverified'].indexOf(f.bucket), ['critical', 'high', 'medium', 'low', 'nit'].indexOf(f.severity)]
  const shown = out.findings.filter(f => f.bucket !== 'dropped').sort((x, y) => rank(x)[0] - rank(y)[0] || rank(x)[1] - rank(y)[1] || x.path.localeCompare(y.path))
  const findings = out.findings.map(f => ({ ...f, id: f.n, number: shown.indexOf(f) + 1 || null, raised_by: f.raisedBy }))
  assert.deepEqual(findings.map(f => f.number), [3, 1, 2, null, 4])
  const captured = input({
    reviewers: { ...Object.fromEntries(out.reviewers.map(r => [r.key, { state: r.status, detail: r.detail }])), ocr: { state: 'skipped', reason: 'small-diff' }, codex: { state: 'skipped', reason: 'not-logged-in' } },
    verify_failed: out.verifyFailed, proof_check_failed: out.proofCheckFailed, second_look_failed: out.secondLookFailed, semgrep: out.semgrepFailed ? 'failed' : 'ok', findings,
  })
  const run = record(captured)
  assert.deepEqual(Object.keys(run.data.reviewers).sort(), [...SIX].sort())
  const log = jsonl([decision([ref(run, 1)], 'applied', { severity: 'critical' }), decision([ref(run, 2)], 'rejected', { sources: ['code-review'] })])
  const text = report([run.path], log)
  summary(text, { Runs: 1, 'Incomplete runs': 1, 'Unattributed findings': 0, 'Merged findings': 5, Verified: 2, Proven: 2, 'Shared verified': 1, 'Unique verified': 1,
    Refuted: 1, Unresolved: 2, 'Pre-existing': 0, 'Unlinked decisions': 0, Conflicts: 0 })
  const [c] = cohorts(text)
  assert.deepEqual([c.panel, c.partial], ['code-review+context+live+security', true])
  for (const [key, want] of [
    ['context', { Attempted: 1, Completed: 1, Failed: 0, Reported: 3, Shared: 1, 'Unique verified': 0, Refuted: 1, Unresolved: 1 }],
    ['code-review', { Attempted: 1, Completed: 1, Notes: 1, Reported: 2, Shared: 1, 'Unique verified': 1 }],
    ['security', { Attempted: 1, Completed: 0, Failed: 1, Reported: 0 }],
    ['live', { Attempted: 1, Completed: 1, Reported: 1, Unresolved: 1 }],
    ['ocr', { Attempted: 0, Skipped: 1 }], ['codex', { Attempted: 0, Skipped: 1 }],
  ]) counts(c.reviewer(key), want)
  // The second look replaced a REFUTED, and NOT REPRODUCED counts at its lowered severity
  for (const [severity, Merged, Verified, Unresolved] of [['critical', 1, 1, 0], ['high', 1, 1, 0], ['medium', 2, 0, 2], ['low', 1, 0, 0]]) counts(c.severity(severity), { Merged, Verified, Unresolved })
  assert.deepEqual(decided(text, LINKED), ['fix|applied|critical|1', 'fix|rejected|high|1'])
  assert.deepEqual(decided(text, BY_REVIEWER), ['code-review|fix|applied|1', 'code-review|fix|rejected|1', 'context|fix|applied|1'])

  // The manual fallback holds the same rows in verifier order: same report
  const manual = record({ ...captured, run_id: run.id, findings: [...findings].reverse() })
  assert.deepEqual(report([manual.path], log).split('\n').sort(), text.split('\n').sort())
}

// How linked decisions are compared, and rules the cases above leave open
{
  const run = record(input({ findings: [finding(1), finding(2)] }))
  const on = (numbers, verdict, over) => decision(numbers.map(n => ref(run, n)), verdict, over)
  const LEFT_OUT = 'Linked decisions left out because of a conflict'
  for (const [name, a, b, Conflicts, replayed, linked] of [
    ['same row', {}, {}, 0, 1, 1],
    ['severity', {}, { severity: 'low' }, 1, 0, 0],
    ['no severity', {}, { severity: undefined }, 1, 0, 0],
    ['auto and asked', { mode: 'ship', via: 'auto' }, { mode: 'ship', via: 'asked' }, 1, 0, 0],
    ['auto and no via', { mode: 'ship', via: 'auto' }, { mode: 'ship' }, 1, 0, 0],
    ['via outside ship', { via: 'auto' }, {}, 0, 1, 1],
    ['legacy fix', {}, { decision: 'fix' }, 1, 0, 0],
    ['modes', { mode: 'draft' }, { mode: 'ship' }, 0, 0, 2],
    ['unrecognised decisions', { decision: CANARY }, { decision: [CANARY] }, 1, 0, 0],
    ['unrecognised severities', { severity: CANARY }, { severity: { a: CANARY } }, 1, 0, 0],
    ['unrecognised modes', { mode: CANARY }, { mode: CANARY + '2' }, 0, 0, 2],
    ['same unrecognised row', { mode: CANARY, severity: CANARY, decision: CANARY }, { mode: CANARY, severity: CANARY, decision: CANARY }, 0, 1, 1],
  ]) {
    const out = report([run.path], jsonl([on([1], 'applied', a), on([1], 'applied', b)]))
    summary(out, { Conflicts, 'Replayed decisions': replayed, [LEFT_OUT]: Conflicts ? 2 : undefined }, name)
    assert.deepEqual([total(out, LINKED), total(out, BY_REVIEWER), total(out, HISTORY)], [linked, linked, 0], name)
  }
  for (const order of [['high', 'low', 'low'], ['low', 'high', 'low'], ['low', 'low', 'high']]) {
    summary(report([run.path], jsonl(order.map(severity => on([1], 'applied', { severity })))), { Conflicts: 1, 'Replayed decisions': 1 }, order.join())
  }
  // Different sets of findings are different decisions, whatever their severity
  const overlap = report([run.path], jsonl([on([1], 'applied'), on([1, 2], 'applied', { severity: 'low' })]))
  summary(overlap, { Conflicts: 0, 'Replayed decisions': 0 })
  assert.deepEqual([decided(overlap, LINKED), decided(overlap, BY_REVIEWER)], [['fix|applied|high|1', 'fix|applied|low|1'], ['context|fix|applied|2']])
  // A conflict on one finding also leaves out the row it shares with another: the report says how many
  summary(report([run.path], jsonl([on([1], 'applied'), on([1], 'rejected'), on([1, 2], 'applied')])), { Conflicts: 1, [LEFT_OUT]: 3 })

  const old = report([], jsonl([
    { mode: 'address', decision: 'skipped', severity: 'low', sources: ['full-review:security'], verified: 'live', duration_s: 'x', cost_usd: 1 },
    { mode: 'address', decision: 'skipped', severity: 'low', category: 'status', sources: ['ocr', 'someone'], verified: 'maybe', duration_s: 2, cost_usd: -1 },
    { mode: 'fix', decision: 'skipped', severity: 'low' }]))
  assert.deepEqual(decided(old, HISTORY), ['address|deferred|low|1', 'address|other|low|1', 'fix|other|low|1'])
  for (const field of ['sources', 'verified', 'runtime', 'cost']) counts(coverage(old, field), { 'Rows with it': 2, 'Usable rows': 1 })
  assert.deepEqual(tables(old).flat().filter(r => r.Source).map(r => `${r.Source}|${r.Rows}`), ['ocr|1', 'security|1', 'other source|1'])

  // Partial sample: each cause alone, and not for a clean one
  const partial = (runs, log) => /^Partial sample/m.test(report(runs.map(r => r.path), log && jsonl(log)))
  assert.deepEqual([partial([run]), partial([run], [on([1], 'applied')])], [false, false])
  assert.deepEqual([partial([run], [decision(null, 'applied')]), partial([run], [on([1], 'applied'), on([1], 'rejected')]),
    partial([record(input({ findings: [finding(1, { raised_by: [] })] }))]), partial([record(input({ verify_failed: true }))])], [true, true, true, true])

  const failed = report([record(input({ verify_failed: true, proof_check_failed: true, second_look_failed: true, semgrep: 'failed' })).path])
  summary(failed, { 'Verification failed': 1, 'Proof check failed': 1, 'Second look failed': 1, 'Semgrep failed': 1 })

  for (const entry of [{ state: 'ok', reason: 'other' }, { state: 'unobserved' }]) {
    assert.equal(cli(['record', '--dir', dir()], JSON.stringify(input({ reviewers: states({ ocr: entry }) }))).status, 1, JSON.stringify(entry))
  }
  assert.equal(cli(['report', '--decisions', put(''), '--decisions', put('')]).status, 2, 'a second log is refused, not dropped')
  assert.equal(cli(['record', '--dir', dir()], JSON.stringify(input({ reviewers: { ...states(), [CANARY]: { state: 'ok' } } }))).status, 1, 'unknown reviewer key')
  summary(report([run.path], jsonl([true, 1.5, '1'].map(number => decision([{ run_id: run.id, number }], 'applied')))), { 'Unresolved references': 3 })
}

// Optional model and effort per reviewer: validated on the way in and again from a stored file
{
  const on = entry => input({ reviewers: states({ context: entry }) })
  const stores = entry => assert.deepEqual(record(on(entry)).data.reviewers.context, entry)
  for (const state of ['ok', 'note', 'failed', 'launched']) stores({ state, model: 'claude-opus-5-6', effort: 'medium' })
  for (const model of ['opus', 'sonnet', 'a.b_c-1', 'a'.repeat(64)]) stores({ state: 'ok', model })
  for (const effort of ['low', 'medium', 'high', 'xhigh', 'max']) stores({ state: 'ok', effort })

  const bad = dir()
  for (const [field, value, state = 'ok'] of [
    ...['Opus', CANARY, 'claude opus', '', 'a'.repeat(65), 'opus\n', null, 1, ['opus']].map(v => ['model', v]),
    ...['Medium', CANARY, 'minimal', '', 'high\n', null, 1, ['high']].map(v => ['effort', v]),
    ['model', 'opus', 'skipped'], ['effort', 'medium', 'skipped'],
  ]) {
    const r = cli(['record', '--dir', bad], JSON.stringify(on({ state, [field]: value })))
    const label = `${state} ${field} ${JSON.stringify(value)}`
    assert.equal(r.status, 1, `${label}: ${r.stdout}`)
    assert.match(r.stderr, new RegExp(`invalid field: ${field}$`, 'm'), label)
    assert.deepEqual(readdirSync(bad), [], label)
  }

  const { data } = record(on({ state: 'ok' }))
  const stored = entry => put(JSON.stringify({ ...data, reviewers: { ...data.reviewers, context: entry } }))
  const broken = [{ state: 'ok', model: 'Opus' }, { state: 'ok', model: CANARY }, { state: 'ok', model: null }, { state: 'ok', effort: 'extreme' },
    ...['skipped', 'unobserved'].flatMap(state => [{ state, model: 'opus' }, { state, effort: 'medium' }])]
  for (const entry of broken) summary(report([stored(entry)]), { Runs: 0, 'Malformed records': 1 }, JSON.stringify(entry))
}

// The by-model table of each cohort, in report order (null: no table), rows as "cell|cell|..."
const BY_MODEL = ['Reviewer', 'Model', 'Effort', 'Attempted', 'Completed', 'Reported', 'Verified', 'Unique verified', 'Refuted', 'Runtime (s)', 'Cost (USD)']
const byModel = text => blocks(text).filter(b => /^## (Primary|Later round|Unknown phase) /.test(b)).map(b => {
  const [before, after] = b.split('\n### By reviewer model and effort\n')
  if (after === undefined) return null
  assert.match(before, /^### Unique verified by severity$/m, 'the table comes after the existing ones')
  const rows = tables(after)[0]
  assert.deepEqual(Object.keys(rows[0]), BY_MODEL)
  return rows.map(r => Object.values(r).join('|'))
})
const skip = { state: 'skipped', reason: 'other' }
const only = over => ({ ...Object.fromEntries(SIX.map(k => [k, skip])), ...over })
const dropped = { number: null, bucket: 'dropped', verdict: 'REFUTED', regression: 'unknown' }

// One legacy run and two live testers on different models in one cohort: each row counts only its own runs
{
  const run = (context, live, findings) => record(input({ reviewers: only({ context: { state: 'ok', ...context }, live: { state: 'ok', ...live } }), findings })).path
  const by = (id, ...raised_by) => finding(id, { raised_by })
  const no = id => finding(id, { ...dropped, raised_by: ['live'] })
  const legacy = run({}, { duration_s: 100, cost_usd: 4 }, [by(1, 'live')])
  const sonnet = run(OPUS, { ...SONNET, duration_s: 10, cost_usd: 0.25 }, [by(1, 'live', 'context'), no(2), no(3)])
  const opus = run(OPUS, { ...OPUS, duration_s: 30.5, cost_usd: 1.5 }, [by(1, 'live'), by(2, 'live'), by(3, 'live'), by(4, 'live', 'context'), no(5)])
  const rows = [
    'context|opus|medium|2|2|2|2|0|0|unknown (0/2)|unknown (0/2)',
    'context|unknown|unknown|1|1|0|0|0|0|unknown (0/1)|unknown (0/1)',
    'live|opus|medium|1|1|5|4|3|1|30.5 (1/1)|1.5 (1/1)',
    'live|sonnet|high|1|1|3|1|0|2|10 (1/1)|0.25 (1/1)',
    'live|unknown|unknown|1|1|1|1|1|0|100 (1/1)|4 (1/1)',
  ]
  const text = report([legacy, sonnet, opus])
  assert.deepEqual(byModel(text), [rows])
  const [c] = cohorts(text)
  assert.equal(c.runs, 3)
  counts(c.reviewer('live'), { Attempted: 3, Reported: 9, 'Unique verified': 4, Refuted: 3 }) // the existing table still counts all three

  // A cohort where nothing records either field has no table, beside one that has it
  const elsewhere = record(input({ caller: 'ship' })).path
  assert.deepEqual(byModel(report([legacy, sonnet, opus, elsewhere])), [null, rows])
  assert.doesNotMatch(report([legacy, elsewhere]), /By reviewer model and effort/)

  // The limit about those rows comes only with them
  const limit = /^- Rows by model and effort are not like for like/m
  assert.match(text, limit)
  for (const none of [report([legacy, elsewhere]), report([], put(''))]) assert.doesNotMatch(none, limit)
}

// Attempted entries of every state, either field alone, sums over the runs of a row, and the row order
{
  const run = (ocr, live, findings = []) => record(input({ verify_failed: true, reviewers: only({ ocr: { state: 'ok', ...ocr }, live }), findings })).path
  const paths = [
    run({}, { state: 'ok', ...OPUS, duration_s: 12.5 }, [finding(1, { raised_by: ['live'] }), finding(2, { raised_by: ['live', 'ocr'] })]),
    run({ model: 'sonnet' }, { state: 'note', ...OPUS }, [finding(1, { ...dropped, raised_by: ['live'] })]),
    run({ model: 'claude-opus-5-6' }, { state: 'failed', model: 'opus', effort: 'low', duration_s: 3 }, [finding(1, { raised_by: ['live'] })]),
    run({ effort: 'high' }, { state: 'launched', model: 'opus' }),
  ]
  assert.deepEqual(byModel(report(paths)), [[
    'ocr|claude-opus-5-6|unknown|1|1|0|0|0|0|unknown (0/1)|unknown (0/1)',
    'ocr|sonnet|unknown|1|1|0|0|0|0|unknown (0/1)|unknown (0/1)',
    'ocr|unknown|high|1|1|0|0|0|0|unknown (0/1)|unknown (0/1)',
    'ocr|unknown|unknown|1|1|1|1|0|0|unknown (0/1)|unknown (0/1)',
    'live|opus|low|1|0|0|0|0|0|3 (1/1)|unknown (0/1)',
    'live|opus|medium|2|2|3|2|1|1|12.5 (1/2)|unknown (0/2)',
    'live|opus|unknown|1|0|0|0|0|0|unknown (0/1)|unknown (0/1)',
  ]])
  // One field on one reviewer is enough for the table
  for (const one of [{ model: 'opus' }, { effort: 'low' }]) {
    assert.equal(byModel(report([record(input({ reviewers: states({ ocr: { state: 'ok', ...one } }) })).path]))[0]?.length, 6, JSON.stringify(one))
  }
}

// End to end: the workflow's reviewerModels mapped into the record comes out in the report
{
  const { out } = await runWf(l => {
    if (l === 'merge') return { ...merged([F('medium', 'a.py', true, ['live']), F('medium', 'b.py', true, ['context'])]),
      reviewers: [{ key: 'context', status: 'ok' }, { key: 'code-review', status: 'ok' }, { key: 'security', status: 'failed' }, { key: 'live', status: 'ok' }] }
    if (l === 'verify:1') return res([1, 'PROVEN', 'p', '/p/1.sh', true, 'yes'], [2, 'REFUTED', 'nope'])
    if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
    unexpected(l)
  }, { ...baseArgs, liveUi: true, reviewers: ['context', 'code-review', 'security', 'live'].map(key => ({ key, prompt: key })) }, true, l => {
    if (l === 'review:security') throw new Error('boom')
    if (l === 'review:live') return 'NO FINDINGS'
  })
  const findings = out.findings.map(f => ({ ...f, id: f.n, number: f.bucket === 'dropped' ? null : f.n, raised_by: f.raisedBy }))
  const launched = Object.fromEntries(out.reviewers.map(r => [r.key, { state: r.status, ...out.reviewerModels[r.key] }]))
  assert.deepEqual(byModel(report([record(input({ reviewers: only(launched), findings })).path])), [[
    'code-review|sonnet|high|1|1|0|0|0|0|unknown (0/1)|unknown (0/1)',
    'security|sonnet|high|1|0|0|0|0|0|unknown (0/1)|unknown (0/1)',
    'context|opus|medium|1|1|1|0|0|1|unknown (0/1)|unknown (0/1)',
    'live|opus|medium|1|1|1|1|1|0|unknown (0/1)|unknown (0/1)',
  ]])
}
console.log('OK')
