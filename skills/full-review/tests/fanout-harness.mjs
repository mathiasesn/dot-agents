// Stub run of workflows/full-review-fanout.js in the same checkout: node fanout-harness.mjs [path to the workflow]
import { readFileSync } from 'node:fs'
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
  const types = [], calls = [], tries = {}, prompts = {}
  const agent = async (prompt, o) => {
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
  return { out, calls, tries, prompts, by: Object.fromEntries(out.findings.map(f => [f.n, f])) }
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
for (const [args, want] of [[{ ...baseArgs, regressionBase: 'cafe123' }, true], [baseArgs, false]]) {
  const { prompts } = await runWf(l => {
    if (l === 'merge') return merged([F('medium', 'a.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'yes'])
    if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
    unexpected(l)
  }, args)
  assert.equal(prompts['verify:1'].includes('Regression base: cafe123'), want)
  // Not passed: the verifier works it out, so a bug from the branch's earlier commits isn't filed as pre-existing
  assert.equal(prompts['verify:1'].includes('merge-base origin/<default branch>'), !want)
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

// The verifier and the proof checker are told when the code is someone else's; a PR that doesn't say counts as untrusted
for (const [extra, want] of [[{ untrusted: true }, true], [{ pr: { number: 1, baseBranch: 'main' } }, true], [{ pr: { number: 1, baseBranch: 'main' }, untrusted: false }, false], [{}, false]]) {
  const { prompts } = await runWf(l => {
    if (l === 'merge') return merged([F('medium', 'a.py', true)])
    if (l === 'verify:1') return res([1, 'PROVEN', 'p', '/p.sh', true, 'yes'])
    if (l === 'proof-check:1') return res([1, 'UPHELD', 'ok'])
    unexpected(l)
  }, { ...baseArgs, ...extra })
  for (const l of ['verify:1', 'proof-check:1']) assert.equal(prompts[l].includes('- Untrusted: '), want, `${l} ${JSON.stringify(extra)}`)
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
console.log('OK')
