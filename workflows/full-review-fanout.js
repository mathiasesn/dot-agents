export const meta = {
  name: 'full-review-fanout',
  description: 'full-review Steps 2-3.1: parallel reviewers, merge, verify, Opus second look, proof check, sort',
  whenToUse: 'Called by the full-review skill with the reviewer prompts it built. Not for direct use.',
  phases: [
    { title: 'Review', detail: 'the reviewer prompts from full-review Step 2, in parallel' },
    { title: 'Merge', detail: 'merge-and-verify.md items 1-2: parse, dedupe, Live lines' },
    { title: 'Verify', detail: 'merge-and-verify.md item 3 per batch: verifier, Opus second look, proof checker' },
  ],
}

const A = args || {}
// skillDir must be absolute: agents Read the references by this path, and Read needs no `~`.
const missing = ['repoDir', 'diffCmd', 'contextFile', 'scratchpad', 'reviewers', 'skillDir'].filter(k => !A[k])
if (missing.length) throw new Error(`full-review-fanout: missing args ${missing.join(', ')}`)
const SKILL = A.skillDir

// SKILL.md "Models"
const SONNET = { model: 'sonnet', effort: 'high' }
const OPUS = { model: 'opus', effort: 'medium' }
const REVIEWER_MODEL = { context: OPUS, 'code-review': SONNET, live: A.liveUi === true ? OPUS : SONNET }
const modelFor = key => REVIEWER_MODEL[key] || SONNET
// Agents that need no Skill tool run on slim types: general-purpose starts with the whole skill and tool listing
const WORKER = { agentType: 'review-worker' }
const CLERK = { agentType: 'review-clerk' }
const REVIEWER_TYPE = { context: WORKER, codex: WORKER }

const SEVERITIES = ['critical', 'high', 'medium', 'low', 'nit']
const RECHECK = ['critical', 'high', 'medium'] // severities whose proofs the proof checker re-runs
const lower = s => SEVERITIES[Math.min(SEVERITIES.indexOf(s) + 1, SEVERITIES.length - 1)]

const errors = {}
const run = async (prompt, opts) => {
  try { return await agent(prompt, { agentType: 'general-purpose', ...opts }) } catch (e) {
    // Not installed on this machine (agents/review-*.md): switch type at once, without using up the retry
    if (/agent type .* not found/i.test(String(e?.message || e)) && (opts.agentType || 'general-purpose') !== 'general-purpose') {
      log(`${opts.label}: ${opts.agentType} is not installed, using general-purpose`)
      return run(prompt, { ...opts, agentType: 'general-purpose' })
    }
    errors[opts.label] = String(e?.message || e)
    log(`${opts.label} failed: ${errors[opts.label]}`)
    return null
  }
}
// The retry drops the slim type, in case its smaller tool set is what made the agent fail.
// A null result means failed: the call threw or returned nothing.
const retryOnce = async f => (await f({})) ?? (await f({ agentType: 'general-purpose' }))

const scope = [
  `- Repo dir: ${A.repoDir}   (cd here first)`,
  `- Diff: \`${A.diffCmd}\``,
  `- Context file: ${A.contextFile}`,
  A.pr ? `- PR: #${A.pr.number}, base branch ${A.pr.baseBranch}` : '',
  // Fails closed: agents only apply the container rule when told whose code this is
  (A.untrusted ?? true) ? `- Untrusted: another author's code. The rules for another author's PR apply: run it only in a container` : '',
  // Seen in real follow-up reviews: tested at the Diff's start, a bug from the branch's earlier commits was filed as not caused by it
  // Whole files have no change to compare with: the default would resolve to HEAD, and every bug would count as pre-existing
  A.regressionBase === 'none' ? '- Regression base: none (whole-file review: answer `regression: unknown`)' :
  `- Regression base: ${A.regressionBase || `\`git merge-base origin/${A.pr?.baseBranch || '<default branch>'} <the Diff's end>\`, unless the Diff's start is an ancestor of that commit and not equal to it; then the Diff's start`} (run each proof here for \`regression\`. If the code the finding is about does not exist here, the branch added it: answer \`yes\`)`,
].filter(Boolean).join('\n')

// ---- Step 2
phase('Review')
const raw = await parallel(A.reviewers.map(r => () =>
  retryOnce(async o => {
    const out = await run(r.prompt, { label: `review:${r.key}`, phase: 'Review', ...modelFor(r.key), ...REVIEWER_TYPE[r.key], ...o })
    // Not codex: its REVIEWER FAILED comes from the CLI, and a retry would pay for a second Codex run
    if (r.key === 'context' && /^\s*REVIEWER FAILED/.test(out || '')) { errors[`review:${r.key}`] = out.trim().replace(/^REVIEWER FAILED:?\s*/, ''); return null }
    return out
  })
    .then(out => ({ key: r.key, out: out ?? `REVIEWER FAILED: ${errors[`review:${r.key}`] || 'agent returned nothing'}` }))))

// ---- merge-and-verify.md items 1-2 (barrier: dedup needs every reviewer's output)
phase('Merge')
const str = { type: 'string' }
const strs = { type: 'array', items: str }
const MERGED = {
  type: 'object',
  required: ['findings', 'reviewers', 'liveHeader', 'leftovers', 'semgrepSuppressed', 'semgrepFailed'],
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        required: ['severity', 'path', 'lines', 'category', 'title', 'problem', 'impact', 'fix', 'raisedBy', 'live', 'behavioral'],
        properties: {
          severity: { enum: SEVERITIES }, path: str, lines: str, category: str, title: str,
          problem: str, impact: str, fix: str, raisedBy: strs, live: str,
          behavioral: { type: 'boolean', description: 'claims wrong behavior (bug, security, data, race, retry, error handling, performance, test gap): CONFIRMED is not enough for it' },
        },
      },
    },
    reviewers: { type: 'array', items: { type: 'object', required: ['key', 'status'], properties: { key: str, status: { enum: ['ok', 'note', 'failed'] }, detail: str } } },
    liveHeader: { ...strs, description: 'TESTED / NOT TESTED lines that belong to no finding' },
    leftovers: strs,
    semgrepSuppressed: { ...strs, description: '`semgrep · <path>:<line> · <rule id>: <reason>`' },
    semgrepFailed: { ...str, description: 'reason, or empty string' },
  },
}
const merged = (await retryOnce(o => run(
  `Read ${SKILL}/references/merge-and-verify.md and do items 1 and 2 (parse, merge duplicates, give every finding its **Live:** line) on the reviewer replies below. Do not verify anything and do not read the code; that comes later. Return the result in the structured output; \`live\` is the text after "**Live:**".\n\n${scope}\n\n` +
  raw.map(r => `===== reviewer: ${r.key}\n${r.out}`).join('\n\n'),
  { label: 'merge', phase: 'Merge', schema: MERGED, ...OPUS, ...CLERK, ...o })))
if (!merged) throw new Error('full-review-fanout: merge agent failed twice; reviewer replies are in the run journal')

const findings = merged.findings.slice()
  .sort((a, b) => a.path.localeCompare(b.path))
  .map((f, i) => ({ ...f, n: i + 1 }))

// A directory per review: a second review in the same session numbers its findings from 1 again and would overwrite
// the first one's proofs. Hashed, not random, so a resumed run finds its own proofs again.
let hash = 0
for (const c of A.diffCmd + JSON.stringify(findings)) hash = (hash * 31 + c.codePointAt(0)) >>> 0
const scratchpad = `${A.scratchpad}/review-${hash.toString(36)}`
const verifyScope = `${scope}\n- Scratchpad: ${scratchpad}`

// Batches of up to 5, keeping a file's findings together where they fit
const batches = []
for (const f of findings) {
  let b = batches[batches.length - 1]
  const startsFile = !b || b[b.length - 1].path !== f.path
  const fileSize = Math.min(5, findings.filter(g => g.path === f.path).length)
  if (!b || b.length === 5 || (startsFile && b.length + fileSize > 5)) batches.push(b = [])
  b.push(f)
}

const block = f => [
  `${f.n}. ### ${f.severity} · ${f.path}:${f.lines} · ${f.category} · ${f.title}`,
  `**Problem:** ${f.problem}`, `**Impact:** ${f.impact}`, `**Fix:** ${f.fix}`,
  `**Live:** ${f.live}`, `**Raised by:** ${f.raisedBy.join(', ')}`,
].join('\n')

const VERDICTS = {
  type: 'object', required: ['results'],
  properties: { results: { type: 'array', items: { type: 'object', required: ['n', 'verdict', 'detail', 'behavioral', 'regression'], properties: {
    n: { type: 'integer' }, verdict: { enum: ['PROVEN', 'NOT REPRODUCED', 'CONFIRMED', 'REFUTED', 'UNVERIFIED'] },
    // The verifier's call overrides the merge agent's: in a live run the merger tagged an intent finding as behavioral
    behavioral: { type: 'boolean', description: 'true when the finding claims wrong behavior (the PROVEN kinds in the verifier table); false for docs, description, comment, standards, intent, simplification, duplication and lint findings' },
    // Seen in a real review: a bug that the base already had landed in the main list as if the PR caused it
    regression: { enum: ['yes', 'no', 'unknown'], description: 'PROVEN behavior findings: "no" when the same proof fails the same way at the base SHA, "yes" when it passes there or the code did not exist there; "unknown" when not run at the base or not a behavior finding' },
    detail: { ...str, description: 'the text after the verdict, without the proof path' }, proof: { ...str, description: 'run.sh path, if any' },
  } } } },
}
const CHECKS = {
  type: 'object', required: ['results'],
  properties: { results: { type: 'array', items: { type: 'object', required: ['n', 'verdict', 'detail'], properties: {
    n: { type: 'integer' }, verdict: { enum: ['UPHELD', 'REJECTED'] }, detail: str,
  } } } },
}

const verifyPrompt = (items, extra = '') =>
  `You are a verifier. Read ${SKILL}/references/verifier.md and follow its "## Verifier" section exactly. Give each reply line as one structured-output entry instead of plain text.\n\n${verifyScope}\n\nFindings:\n\n${items.map(f => block(f) + (extra && f.earlier ? `\n${extra} ${f.earlier}` : '')).join('\n\n')}`
const checkPrompt = items =>
  `You are a proof checker. Read ${SKILL}/references/verifier.md and follow its "## Proof checker" section exactly. Give each reply line as one structured-output entry instead of plain text.\n\n${verifyScope}\n\nFindings:\n\n${items.map(f => `${block(f)}\n**Proof:** ${f.proof}\n**Verifier saw:** ${f.detail}`).join('\n\n')}`
const byN = res => Object.fromEntries((res?.results || []).map(r => [r.n, r]))

let verifyFailed = false, checkFailed = false, secondLookFailed = false

// ---- merge-and-verify.md item 3: pipeline, no barrier between batches
const verified = findings.length === 0 ? [] : (await pipeline(batches,
  async (batch, _, i) => {
    const res = await retryOnce(o => run(verifyPrompt(batch), { label: `verify:${i + 1}`, phase: 'Verify', schema: VERDICTS, ...SONNET, ...WORKER, ...o }))
    if (!res) verifyFailed = true
    const m = byN(res)
    return batch.map(f => res
      ? { ...f, ...(m[f.n] || { verdict: 'UNVERIFIED', detail: 'verifier gave no verdict for this finding' }) }
      : { ...f, verdict: 'UNVERIFIED', detail: 'verifier failed', failed: true })
  },
  async (rows, _, i) => {
    // Second look: a wrong Sonnet REFUTED would drop a real bug silently
    const redo = rows.filter(f => !f.failed && ['critical', 'high'].includes(f.severity) && ['REFUTED', 'UNVERIFIED', 'NOT REPRODUCED'].includes(f.verdict))
      .map(f => ({ ...f, earlier: `${f.verdict}: ${f.detail}` }))
    if (!redo.length) return rows
    const res = await retryOnce(o => run(verifyPrompt(redo, 'Earlier verdict (may be wrong):'), { label: `second-look:${i + 1}`, phase: 'Verify', schema: VERDICTS, ...OPUS, ...WORKER, ...o }))
    if (!res) secondLookFailed = true
    const m = byN(res)
    const redone = new Set(redo.map(f => f.n))
    // The second look replaces the Sonnet row; its proof and regression must not leak through.
    return rows.map(({ proof, regression, ...f }) => !redone.has(f.n) ? { ...f, proof, regression }
      : { ...f, ...(m[f.n] || { verdict: 'UNVERIFIED', detail: res ? 'second look gave no verdict' : 'second look failed' }), secondLook: true })
  },
  async (rows, _, i) => {
    rows = rows.map(f => f.verdict === 'PROVEN' && !(typeof f.proof === 'string' && f.proof.trim())
      ? { ...f, verdict: 'UNVERIFIED', detail: 'proven without a proof path' } : f)
    // Medium too: /ship-spec auto-fixes through medium without /triage-findings re-running the proof (/address-review also fixes low and nit after re-running and reading each proof)
    const proven = rows.filter(f => f.verdict === 'PROVEN' && RECHECK.includes(f.severity))
    if (!proven.length) return rows
    const res = await retryOnce(o => run(checkPrompt(proven), { label: `proof-check:${i + 1}`, phase: 'Verify', schema: CHECKS, ...SONNET, ...CLERK, ...o }))
    if (!res) checkFailed = true
    const m = byN(res)
    return rows.map(f => !proven.includes(f) ? f
      : { ...f, check: res ? (m[f.n] || { verdict: 'REJECTED', detail: 'checker gave no verdict' }) : null })
  },
)).flatMap((rows, i) => rows ?? (verifyFailed = true, batches[i].map(f => ({ ...f, verdict: 'UNVERIFIED', detail: 'verifier failed', failed: true }))))

// Sort by verdict (merge-and-verify.md item 3)
const sorted = verified.map(f => {
  const proof = f.proof ? ` (proof: ${f.proof})` : ''
  const live = f.raisedBy.includes('live')
  switch (f.verdict) {
    case 'PROVEN':
      if (!f.check && RECHECK.includes(f.severity)) return { ...f, bucket: 'unverified', verifiedLine: `no (proven, not re-checked: checker failed)${proof}` }
      if (f.check?.verdict === 'REJECTED') return { ...f, bucket: 'unverified', verifiedLine: `no (proof rejected: ${f.check.detail})` }
      return { ...f, bucket: f.regression === 'no' ? 'preexisting' : 'main',
        verifiedLine: live ? `reproduced live, re-run: ${f.detail}${proof}` : `proven: ${f.detail}${proof}` }
    case 'CONFIRMED':
      return f.behavioral
        ? { ...f, bucket: 'unverified', verifiedLine: `no (behavior finding without a failing run: ${f.detail})` }
        : { ...f, bucket: 'main', verifiedLine: f.detail }
    case 'NOT REPRODUCED':
      return { ...f, severity: lower(f.severity), bucket: 'unverified', verifiedLine: `no (proof did not reproduce: ${f.detail})${proof}` }
    case 'REFUTED':
      return { ...f, bucket: 'dropped', verifiedLine: f.detail }
    default:
      return { ...f, bucket: 'unverified', verifiedLine: `no (${f.detail})` }
  }
})

const count = b => sorted.filter(f => f.bucket === b).length
log(`${findings.length} merged findings: ${count('main')} main, ${count('preexisting')} not caused by this change, ${count('unverified')} unverified, ${count('dropped')} dropped`)

return {
  reviewers: merged.reviewers,
  reviewerModels: Object.fromEntries(A.reviewers.map(r => [r.key, modelFor(r.key)])),
  proofDir: `${scratchpad}/full-review-verify`,
  verifyFailed, proofCheckFailed: checkFailed, secondLookFailed,
  liveHeader: merged.liveHeader,
  leftovers: merged.leftovers,
  semgrepSuppressed: merged.semgrepSuppressed,
  semgrepFailed: merged.semgrepFailed,
  findings: sorted.map(({ n, severity, path, lines, category, title, problem, impact, fix, raisedBy, live, bucket, verifiedLine, verdict, regression, secondLook }) =>
    ({ n, severity, path, lines, category, title, problem, impact, fix, raisedBy, live, bucket, verified: verifiedLine, verdict, regression: regression || 'unknown', secondLook: !!secondLook })),
}
