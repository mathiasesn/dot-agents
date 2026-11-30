# Grounding hypotheses in external sources

The bare loop invents hypotheses from the agent's own priors. Grounding them in
public prior art raises the hit rate — you apply a technique someone already
showed works on this metric, and you cite it. This applies to any target with prior
art, not just ML:

- **ML metrics** (loss, accuracy) → papers, model/dataset cards, reference code.
- **Latency / throughput** → profiling guides, benchmark write-ups, framework
  perf docs, "we made X N× faster" blogs, the project's own GitHub perf PRs.
- **Bundle / binary size** → bundler docs (tree-shaking, code-split, compression),
  release notes, size-regression issues, `bundlephobia`-style comparisons.

Instead of guessing a learning-rate tweak or a webpack flag, you apply one a source
showed works on this exact metric.

## The one rule: research is OUT of the timed run

External lookups are slow and nondeterministic (results change between runs).
They must **never** run inside `run_budget.sh` — that would make experiments
incomparable and blow the wall-clock cap. Research happens in two places only:

1. **Once, up front** (Phase 1) — build a ranked *idea backlog* before looping.
2. **On stall** (Phase 2) — when K iterations in a row revert or the backlog
   empties, do one more bounded research burst, then keep looping.

Between those, the loop runs offline against the backlog. This keeps the per-run
budget honest and the morning report reproducible.

## The idea backlog (`ideas.md`, git-untracked)

Seed it in Phase 1; treat it as a queue. Each entry is one testable change with a
source, so every hypothesis is traceable to where it came from.

```markdown
# Ideas — direction=min metric=val_bpb  (status: todo | tried→keep | tried→revert)
- [todo] Muon optimizer for 2D params, lr ~0.02 — orthogonalized gradients train LLMs faster. src: hf.co/papers/2604.01472
- [todo] QK-norm in attention — stabilizes large-lr training. src: arxiv 2305.xxxxx
- [tried→keep] cosine→linear LR decay — -0.012 bpb. src: <model card>
- [tried→revert] 2× batch size — +0.008 bpb (worse under fixed step budget). src: hunch
```

Same shape for a non-ML target — the source is a doc/blog/PR instead of a paper:

```markdown
# Ideas — direction=min metric=bundle_bytes
- [todo] enable esbuild minify + tree-shaking on the prod build. src: esbuild.github.io/api/#minify
- [todo] dynamic import() the chart lib so it code-splits out of the entry chunk. src: web.dev/code-splitting
- [tried→keep] swap moment→date-fns — -38 KB. src: bundlephobia comparison
```

Add `ideas.md` to `$(git rev-parse --git-path info/exclude)` alongside `results.tsv`/`run.log`. When
hypothesizing (Phase 2 step 1), pull the top `[todo]` whose risk/effort fits the
per-run budget; after the decision, flip its status and carry the source into the
`results.tsv` hypothesis column (e.g. `muon lr 0.02 [hf 2604.01472]`).

## Tool routing — match the tool to the question

Pick by *what you're asking*, cheapest sufficient tool first.

**Any target** (the backbone for latency/bundle-size/throughput, and the headless
fallback for ML):

| Need | Tool | Notes |
|------|------|-------|
| "What techniques improve metric X?" (fuzzy discovery) | `WebSearch` | month is current; scope with `allowed_domains` (e.g. a framework's docs site) when you know the source. |
| Read a specific page (blog, docs, benchmark, issue) | `WebFetch <url>` | converts to markdown and answers a prompt against it; caches 15 min; no auth (public URLs only). |
| Exact flags / config for a tool (bundler, compiler, runtime) | `WebSearch` the official docs, then `WebFetch` the page | turns a technique into the actual knob to edit. |
| Reference change someone already made | `WebSearch` GitHub PRs/issues, then `WebFetch` the raw diff/file | port the change, don't reinvent it. |

**ML targets** (papers, model cards — richer when present):

| Need | Tool | Notes |
|------|------|-------|
| "What techniques improve metric X?" (fuzzy discovery) | `hf_fs` `search hf://papers <q>` (MCP) · `WebSearch` | the HF paper search is ML-tuned. Scope WebSearch with `allowed_domains:["huggingface.co"]`. |
| Read a specific paper | `curl -s huggingface.co/papers/{id}.md` · `WebFetch` the arXiv/HF URL | `.md` endpoint is reliable, no auth. WebFetch caches 15 min and answers a prompt against the page. |
| Structured paper facts (authors, linked repos, upvotes) | `curl -s huggingface.co/api/papers/{id}` | JSON; includes GitHub/project links. |
| Models/datasets that used a paper's method | `curl -s "huggingface.co/api/models?filter=arxiv:{id}"` | jump from paper → reference implementation. |
| Find a model / SOTA checkpoint | `curl -s "huggingface.co/api/models?search=<q>&sort=downloads&direction=-1&limit=N"` | sort by `downloads`/`likes`/`trendingScore`. No semantic model search exists — use search+sort or go via a paper. |
| Read a model/dataset card (exact hyperparams, recipe) | `hub_repo_details` (MCP) · `curl -s huggingface.co/api/models/{id}` | cards often list the lr/schedule/batch that actually worked. |
| "How do I call this knob in TRL/transformers/peft?" | `hf_fs` docs search (MCP) · `WebFetch` the docs page | turns a technique into the actual API/arg to edit. |
| Recent / trending work | `curl -s huggingface.co/api/daily_papers?sort=trending&limit=20` · `WebSearch` (month is current) | for what's new since the model's knowledge cutoff. |
| HF blog post as text | `WebFetch <url>` · `curl -s -H "Accept: text/markdown" huggingface.co/blog/<slug>` | the `.md` suffix 404s; use the Accept header or WebFetch. |
| Reference implementation / exact code | follow the paper's GitHub (from `/api/papers/{id}`), `WebFetch` raw files | port the technique, don't reinvent it. |

## Unattended / headless caveat

The `claude.ai` Hugging Face MCP tools (`hf_fs`, `hub_repo_details`,
`hub_repo_search`) rely on interactive auth and **may be absent in
cron/headless runs** — the same caveat as background workflows. The loop is meant
to run overnight, so don't make it depend on them. Every MCP lookup above has a
no-auth `curl`/`WebFetch`/`WebSearch` fallback that works headless against public
content; prefer those for anything the unattended loop must do on its own, and use
the richer MCP tools opportunistically when present.

## Replenish-on-stall

Track a consecutive-revert counter. When it hits the threshold (e.g. 3) or
`ideas.md` has no `[todo]` left, pause hypothesizing for one bounded research
burst: search for the *specific* thing that's stuck ("what reduces val_bpb when
LR tuning plateaus", or the error signature of a failed run), append fresh
`[todo]`s with sources, reset the counter, and resume. Cap the burst (a handful of
queries / fetches) so research never dominates the experiment budget. Log the
burst as a `#` comment row in `results.tsv` so the morning review sees why the branch paused.
