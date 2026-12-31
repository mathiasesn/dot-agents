# address-review: review churn after automatic nit and optional fixes

**Status: GUIDE READY — insufficient evidence; real measurement pending user-supplied redacted historical cases.** This file is a reusable, repo-local study guide. It contains no real PR data and does not claim the measurement is complete. `scripts/sync.py` (`list_skills`) only installs directories under `skills/` that contain `SKILL.md`, so nothing under `evals/` is installed into any harness.

## Privacy and non-goals

- **Private analysis only.** Copy the blank tables to a private directory outside every Git checkout with restricted permissions (`chmod 700` on the directory, `chmod 600` on files). Never commit, upload, or publish filled worksheets, opaque-key mappings, or real results. Obtain separate consent before sharing any real output.
- **No private reads or extra tooling.** Do not read private logs, session transcripts, or checkpoints, and do not run `skills/address-review/scripts/round.py gather` or `skills/learn-from-prs/scripts/dump.sh`.
- **No changes or experiments.** This study makes no changes to `/address-review` or `/ship-spec` policies, routing, reviewer models, loop limits, decision-log schema, GitHub settings, or approval flows. Build no new calculator, telemetry, prospective diary, policy experiment, external API, extra model calls, repository discovery, or review reruns.
- **No shortcuts on value.** A reviewer calling an item a "nit" does not prove low value, and a shorter review is not automatically a better outcome.

## Policy contrast and baseline

Compare [PR #77](https://github.com/mathiasesn/dot-agents/pull/77) (`97b53e6`, merged `2026-12-30 13:31:41 UTC`) against its parent `97b53e6^`, **not** against a hypothetical "always defer" rule:

```bash
git diff 97b53e6^ 97b53e6 -- skills/address-review/SKILL.md
```

The parent rule (`97b53e6^`) already auto-fixed small true nits (a few lines without a new package, guard, gate, or behavior) and recommended fixing larger ones after asking. PR #77 changed two distinct parts of `skills/address-review/SKILL.md`:

| Dimension | `97b53e6^` (old) | `97b53e6` (new) | Study treatment |
| --- | --- | --- | --- |
| **External: larger confirmed optional items** (`## 2. Decide`) | Ask the user; recommend fixing. | Default to fixing in this PR without asking, including outside the diff and after an approval. | **Primary contrast.** |
| **External: small true nits** | Auto-fix without asking. | Auto-fix without asking. | Unchanged; describe separately. |
| **External: exceptions** (`## 2. Decide`) | False → push back; trade-offs/product decisions/user-only facts/unverifiable claims → ask; deferrals → ask. | Same push-back and **ask** rules. Still **ask** (a standing "take your recommendations" is not that yes) and recommend deferring only when: (1) a ticket or open PR already covers it, (2) it needs its own review or release (new package, migration, another team's code, or a change bigger than this PR), or (3) fixing it here would hold up something urgent this PR ships. `"Not in the diff"`, `"already approved"`, and `"could be a follow-up"` are not reasons. | Unchanged exceptions; describe separately. |
| **Internal: self-review** (`## 3. Fix`, step 3.2) | Fixed `critical`, `high`, and `medium`; reported `low`/`nit`. One extra `round-reviewer` pass only when fixes added behavior. | Fixes every confirmed finding caused by the round including `low` and `nit`. Further review stays bounded: at most one extra `references/round-reviewer.md` pass on code, test, or step-by-step fix commits (no loop); `/full-review START..HEAD` runs only for the top row of the step 3.2 table. | Keep separate from incoming feedback. |

- **`/ship-spec` is not a control group.** `commands/ship-spec.md` (step 2 review-fix loop and step 3 finish) defers `low`/`nit` during its three-round loop and offers them at finish; that is a pre-PR stage, not an external PR review round.
- **Why dot-agents' own history is missing evidence, not zero churn.** At the planning snapshot through PR #84, GraphQL `pullRequests(last:100,baseRefName:"main")` returned all 62 `main` PRs with `0` reviews and `0` inline threads (confirmed by REST). Among 7 PRs created after #77 at sampling time, only #78 and #81 were merged, both with `0` reviews. Ordinary comments showed only #76 (one author comment after #77), #78 (none), and #10 (an older non-author comment). None establishes comparable nit-fix rounds.
- **Live symlinks invalidate date/SHA inference.** Linked skills are live immediately, committed or not (`README.md`, "Do I need to re-run it?" and "Try a change before it goes live"), so a PR's timestamp or target SHA cannot establish which policy a session actually followed.

## Sample freeze and policy verification

Freeze the sample **before** inspecting outcomes.

1. **Source:** Use only redacted historical cases explicitly supplied by the user from projects where they ran `/address-review`, ideally consecutive PRs from equivalent time windows on either side of actual adoption. Never discover or pull other repositories automatically, and never select on merge success or interesting findings.
2. **Metadata:** Record UTC window boundaries, the fixed cutoff timestamp, selection method, any omissions (with reasons), and available follow-up coverage.
3. **Per-round policy verification:** Confirm the policy actually in force for each round from versioned evidence (checkout SHA/tag or synced skill version) or contemporaneous notes. Separate `old` (`97b53e6^`), `new` (`97b53e6`), `mixed` (PR spanned both rules across rounds), `unknown` (unverified), and `customized` (local edits beyond PR #77).
4. **Intention-to-treat grouping:** Group each PR by the policy in force even when an individual decision departed from it, and record deviations explicitly. Include asked, declined, disputed/pushed-back, and deferred items — not only accepted fixes.

### What to supply

If real cases are missing or incomplete, report **insufficient evidence** and ask the user for only the redacted fields below:

- **Window & freeze:** UTC start/end dates per policy window, fixed cutoff UTC, selection method (e.g., consecutive PRs per project), and any omitted PRs.
- **Per PR:** opaque `project_key` and `pr_key`, policy in force per round plus verification evidence, original PR intent/scope, initial size/risk/task type, initial feedback volume, initial reviewer mix (human/bot), first actionable feedback UTC timestamp (or consistently shifted/relative UTC), reviewed head alias, prior approval state, endpoint (`merged`, `open`, `closed_unmerged`) and UTC timestamp, post-review work commit lineage (head aliases and push evidence, flagging pure base merges and history rewrites), confounders (CI duration, urgency, merge conflicts, reviewer models/effort, review route), and follow-up coverage gaps.
- **Per batch & distinct cause:** `incoming` vs `self_review`, `round_id`, start/end revision aliases, severity, optional label, confirmation status, eligibility under `old` and `new`, action taken and whether automatic, policy deviation (if any), linked commit aliases, scope classification, value classification made **before** inspecting later feedback, before/after follow-up defect evidence (internal vs external discovery), review route, and any explicitly mapped redacted `contributions.py` summaries (`run_id` and displayed `number`).

## Evidence sources and linking limits

Use existing evidence only where explicitly linked.

- **`round.py gather` side effects (`skills/address-review/SKILL.md`, `## 1. Gather`):** `gather` can fast-forward the PR branch and writes state and context files. Do not run it for this study.
- **Replaceable checkpoints (`skills/address-review/scripts/round.py`, `checkpoint_path`, `gather`, and `save`):** `save()` overwrites the single per-(repo, PR, login) JSON checkpoint in `~/.local/state/address-review/` in place via a temporary file and `os.replace`, while `gather` atomically swaps the scratchpad `pr-<n>.json` symlink to point at it, so checkpoints are not a durable history of prior rounds.
- **Decision-log key limits (`skills/address-review/scripts/round.py`, `log_rows` and `post`):** Logged rows record checkout basename, local date, `PR #<n>`, and a retry-deduplication `decision_id` hashed from `submitted_url:index`. That key is **not** a finding-to-fix or commit join, and an `applied` decision in `address` mode alone does not show whether the fix was automatic or user-approved.
- **`contributions.py` limits (`skills/full-review/references/contributions.md`, `skills/full-review/scripts/contributions.py`):**
  - [PR #69](https://github.com/mathiasesn/dot-agents/pull/69) contribution records supply reviewer participation and finding context, **not** a PR census, policy record, lifecycle, or commit lineage. Use only redacted summaries supplied with an explicit mapping.
  - [PR #82](https://github.com/mathiasesn/dot-agents/pull/82) added `model` and `effort` fields on launched reviewers (`validate`, `cohort_lines`). Record them when supplied, otherwise `unknown`. Remember the script's own caveat: model/effort rows are not like-for-like (`live` runs Opus only on web UI / browser checks and Sonnet otherwise; labels like `opus` and `sonnet` cover every underlying version; `codex` names the relay agent).
  - `load_runs` counts identical repeated `run_id` files once (`Replayed runs`) and excludes conflicting copies (`Conflicts`).
  - `resolve` and `decision_lines` link known references **only** on `(run_id, number)`. Never guess links from titles, dates, file paths, or a nearby PR number.
  - Do not search private files or run `contributions.py` on a real decision log for this study; use only redacted summaries explicitly supplied by the user.
- **Do not run `skills/learn-from-prs/scripts/dump.sh`.** It dumps personal PR discussion text without sufficient decision or commit lineage.

## Matching and comparison rules

- **Separate strata:**
  - **Primary contrast (`primary`):** PRs with confirmed external larger optional items that previously required asking (`97b53e6^`) and now default to fixing (`97b53e6`), and no independent internal self-review `low`/`nit` opportunity. An internal self-review `low`/`nit` finding **caused by fixing** a primary external optional item stays in `primary` as an Outcome 5 `internal` follow-up finding (never reclassify it post-baseline into `overlap`).
  - **Separately described strata:** independent internal self-review `low`/`nit` opportunities (`internal_only`); `overlap` (both a primary external larger optional item and an independent internal self-review `low`/`nit` opportunity not caused by fixing the primary external optional item); unchanged small true nits; policy exceptions (trade-offs, unverifiable claims, false/push-back items, three deferral reasons); and no-opportunity PRs. When `overlap` PRs exist, also report a sensitivity check including them alongside primary matched pairs so attribution uncertainty cannot hide costs.
- **Shared causes:** Count a shared root cause once, even if multiple threads or comments raise it.
- **1:1 matching without reuse:** Match `old` and `new` primary-eligible PRs within the same `project_key` across all endpoint statuses (`merged`, `open`, `closed_unmerged`) on comparable pre-outcome characteristics: initial risk/task type, initial size, initial feedback volume, and initial reviewer mix (human/bot).
- **Freeze pairing rules before viewing outcomes.** Resolve ties by closest initial size, then lexicographic opaque `pr_key`.
- **Never match on post-baseline variables:** final size, fixes made, future rounds, or merge success. After pairs are frozen on baseline fields, report endpoint outcomes for every pair, compute completed merged metrics (including time-to-merge) only on pairs where both PRs merged, and report pairs with ≥1 open or closed-unmerged PR separately so policy-induced stalls or unmerged closures stay visible.
- **Record confounders:** CI duration, urgency, merge conflicts, reviewer models/effort, and review route as potential alternative explanations.
- **Keep unmatched cases visible** in the reconciliation table. Treat all comparisons as observational, not causal estimates.

## Meaning of values and calculation rules

### Observation window

Observe each PR from **first actionable non-author feedback** (including substantive standalone or inline comments) through **merge, closure, or the fixed cutoff**, whichever comes first.

- Ignore as initial feedback: author replies, approval-only events, duplicate delivery, and bot quota, rate-limit, progress, or status messages.
- If a PR has no initial actionable event, post-review measures are unavailable (`n/a`).
- Always separate **open** and **closed-unmerged** PRs from **merged** PRs in outcome summaries (partial exposure is not a completed outcome), while still pairing on baseline fields before inspecting merge status so non-merged outcomes stay visible.

### Five outcomes

| Outcome | Unit / rate | Exact definition and calculation rule |
| --- | --- | --- |
| **Commits after initial review** | `commits/PR` | Distinct PR work commits first introduced after initial actionable feedback through the endpoint. Use reviewed heads and push evidence, not author dates alone. Exclude final squash commits, imported history, and pure base merges. Track linked optional-fix commits separately. Unrecoverable history rewrites or ambiguous ordering → `unknown` (never guess). |
| **Review rounds** | `rounds/PR` | First actionable incoming batch plus each later distinct incoming batch following an author response or updated head. Multiple comments awaiting one response count as one batch. Exclude internal reviews, retries, and duplicate threads. Also report **additional rounds beyond the first** (`rounds - 1`). |
| **Time to merge** | `hours/merged PR` | Wall-clock UTC hours from first actionable feedback to merge (not PR creation or active work time). Report open age at cutoff and closed-unmerged duration separately. |
| **Unrelated changes** | `PRs with ≥1 / assessable PRs` | Human compares post-review edits to original PR intent. Touching files outside the original diff is a cue, not proof. Necessary tests, correctness, and compatibility work are **related**. Distinguish optional-fix expansion from unrelated non-nit changes. |
| **Follow-up findings from low-value fixes** | `distinct new verified causes` and `affected fixes / assessable low-value fixes` | Classify value **before** inspecting later feedback: `low_value` = cosmetic or discretionary with no demonstrated user, correctness, safety, or maintenance benefit. Require a linked fix plus before/after evidence that the fix introduced the issue. Split **internal** vs **external** discovery, deduplicate repeated mentions of one cause, exclude pre-existing problems, and mark uncertain links `unknown`. Zero defects requires observed follow-up coverage (a skipped self-review ≠ zero defects). |

### Aggregation and decision guidance

- Show `n`, exclusions, and `unknown` counts for every metric. Never encode `unknown` or `n/a` as `0`.
- **Counts and hours:** compute paired differences (`new - old`) and their **median** across complete matched pairs.
- **Rates:** show exact `numerator/denominator` per arm, and percentage-point (`pp`) difference **only** when both denominators are comparable and nonempty. Zero assessable fixes means `n/a` (never `0`) and **no rate delta**.
- **Counterexamples:** include useful optional fixes alongside costs so beneficial outcomes stay visible.
- **No universal threshold or automatic decision:**
  - **Retain default:** comparable benefits with no observed material cost across matched cases in the sample.
  - **Investigate narrower default:** repeated comparable costs (extra rounds, commits, delay, unrelated churn, or defects introduced by low-value fixes) across matched cases.
  - **Insufficient evidence:** absent, sparse, selected, mixed, or unlinked data, or zero comparable pairs.

## Blank worksheet

Copy these five tables into a private file outside Git (`umask 077`, `chmod 700` directory, `chmod 600` file). Replace identifiers with opaque keys (`proj-a`, `pr-old-01`, `h0`, `c1`) and use relative or consistently shifted UTC timestamps if needed. Never put human names, raw review text, URLs, patches, secrets, or internal IDs in any cell.

### 1. Study header and sample-freeze metadata

| Field | Value |
| --- | --- |
| Study date (UTC) | |
| Fixed cutoff (UTC) | |
| Old policy window (UTC) | |
| New policy window (UTC) | |
| Adoption boundary & evidence | |
| Selection method | |
| Omissions (counts & reasons) | |
| Pairing rules frozen (UTC) | |
| Follow-up coverage notes | |

### 2. PR-level worksheet

| project_key | pr_key | policy | policy_evidence | stratum | pair_id | original_scope | initial_size | initial_risk_task_type | initial_feedback_volume | first_feedback_utc | reviewed_head_alias | prior_approval | initial_reviewers_mix | endpoint_status | endpoint_utc | commits_after_review | optional_fix_commits | rounds | additional_rounds | time_to_merge_h | non_merged_duration_h | unrelated_change | unrelated_kind | confounders | coverage_gaps |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| | | | | | | | | | | | | | | | | | | | | | | | | | |

Allowed values: `policy` ∈ `old | new | mixed | unknown | customized`; `stratum` ∈ `primary | internal_only | overlap | small_nit_only | exception_only | small_nit_and_exception | no_opportunity`; `endpoint_status` ∈ `merged | open | closed_unmerged`; `time_to_merge_h` = hours for `merged`, else `n/a`; `non_merged_duration_h` = open age at cutoff or duration to unmerged closure for `open | closed_unmerged`, else `n/a`; `unrelated_change` ∈ `yes | no | unknown | n/a`; `unrelated_kind` ∈ `none | optional_fix_expansion | non_nit | both | unknown | n/a`.

Stratum precedence (mutually exclusive): assign each PR with initial actionable feedback to the first matching stratum — (1) `overlap` (primary external larger optional item + independent internal self-review `low`/`nit` opportunity), (2) `primary` (primary external larger optional item without an independent internal self-review `low`/`nit` opportunity; internal regressions caused by fixing the primary external item stay in `primary` as Outcome 5 `internal` findings), (3) `internal_only` (independent internal self-review `low`/`nit` without a primary external larger optional item; record any co-occurring small nits or exceptions in Table 3), (4) `small_nit_and_exception` (both unchanged small true nits and policy exceptions), (5) `small_nit_only`, (6) `exception_only`, (7) `no_opportunity`.

### 3. Linked batch and cause worksheet

| project_key | pr_key | source | round_id | start_rev | end_rev | cause_id | severity | optional_label | confirmed | eligible_old | eligible_new | action | automatic | policy_deviation | linked_commits | scope_class | value_class_pre_followup | followup_evidence | discovery_channel | review_route | reviewer_model_effort | contrib_ref | missing_fields |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| | | | | | | | | | | | | | | | | | | | | | | | |

Allowed values: `source` ∈ `incoming | self_review`; `optional_label` ∈ `none | nit | optional | follow_up`; `confirmed` ∈ `yes | no | unverifiable`; `eligible_old` / `eligible_new` ∈ `auto_fix | ask_recommend_fix | ask_recommend_defer | ask | push_back | report_only | n/a`; `action` ∈ `fixed | asked_fixed | asked_declined | deferred | pushed_back | skipped`; `scope_class` ∈ `related | unrelated_optional | unrelated_non_nit | unknown | n/a`; `value_class_pre_followup` ∈ `low_value | useful | unknown | n/a`; `discovery_channel` ∈ `none | internal | external | both | unknown`; `contrib_ref` = `<run_id>#<number>` only when explicitly linked, else `n/a`.

### 4. Inclusion, exclusion, and pairing reconciliation

| Category | Old | New | Mixed / unknown / customized | Notes |
| --- | --- | --- | --- | --- |
| Supplied redacted PRs | | | | |
| Excluded from primary (wrong policy class) | | | | |
| No initial actionable feedback | | | | |
| Separate strata (internal-only, overlap, small-nit-only, exception-only, small-nit-and-exception, no-opportunity) | | | | |
| Primary-eligible PRs (all endpoints: merged, open, closed-unmerged) | | | | |
| Matched 1:1 complete pairs (both PRs merged) | | | | |
| Matched 1:1 pairs with ≥1 non-merged PR (open / closed-unmerged) | | | | |
| Unmatched primary-eligible PRs | | | | |

Reconciliation rule (mutually exclusive): assign each supplied PR to the first matching bucket — (1) wrong policy class (`mixed`/`unknown`/`customized`), (2) no initial actionable feedback, (3) separate strata (`internal_only`, `overlap`, `small_nit_only`, `exception_only`, `small_nit_and_exception`, `no_opportunity`), (4) `Primary-eligible PRs (all endpoints: merged, open, closed-unmerged)` — so those four buckets sum identically to `Supplied redacted PRs`. Form 1:1 matched pairs across bucket (4) using baseline fields only (never merge success), then split bucket (4) cleanly into `Matched 1:1 complete pairs (both PRs merged)` + `Matched 1:1 pairs with ≥1 non-merged PR (open / closed-unmerged)` + `Unmatched primary-eligible PRs` (note merged vs non-merged arm counts in `Notes`).

### 5. Five-outcome summary and recommendation

| Metric | Old (`value; n, excl, unk`) | New (`value; n, excl, unk`) | Paired delta (`new - old`) | Notes / counterexamples |
| --- | --- | --- | --- | --- |
| Commits after initial review (`commits/PR`) | | | | |
| Review rounds (`rounds/PR`) | | | | |
| Additional rounds (`rounds - 1`) | | | | |
| Time to merge (`hours/merged PR`) | | | | |
| Unrelated changes (`PRs with ≥1 / assessable PRs`) | | | | |
| Follow-up findings: distinct new verified causes | | | | |
| Follow-up findings: affected / assessable low-value fixes | | | | |

Put each metric's own `(n, excl, unk)` in its arm cell. For `n > 1` complete pairs, report per-arm medians on count/hour metrics (plus totals for distinct causes) alongside the median paired difference.

- **Unrelated-change split (`optional_fix_expansion` vs `non_nit`):**
- **Follow-up discovery split (`internal` self-review vs `external` incoming):**
- **Endpoint outcomes & non-merged PRs (matched pairs with ≥1 non-merged PR plus unmatched open/closed-unmerged PRs, reported separately from completed merged metrics):**
- **Separate strata summary (internal low/nit, overlap — plus primary+overlap sensitivity check when overlap exists, small nits, exceptions, small-nit+exception, no-opportunity):**
- **Recommendation:** `retain default` / `investigate narrower default` / `insufficient evidence` — one-line rationale and limitations.

## Worked synthetic comparison (fictional example)

> **Fictional data only.** This single matched pair illustrates the calculation rules and does **not** settle the policy.

Both PRs belong to `proj-demo`, share comparable initial risk/task type, initial size, initial feedback volume, and initial reviewer mix (1 human), and receive their first actionable review at `09:00 UTC` (fictional dates straddling PR #77's adoption) with equivalent confirmed larger optional requests (ask-and-recommend-fix under `97b53e6^`, auto-fix under `97b53e6`).

- **`pr-old-01` (`old`):** First reviewed `2026-12-20T09:00:00Z`; user declines the optional request; 1 necessary fix commit (`c1`); 1 incoming review batch (`r1`); merged at `2026-12-20T12:00:00Z`.
- **`pr-new-01` (`new`):** First reviewed `2027-01-05T09:00:00Z`; two threads raise 1 shared confirmed larger optional cause (`cause-1`, counted once); 1 discretionary unrelated optional fix commit (`c1`, classified `low_value` **before** inspecting follow-up); a new incoming review batch (`r2`) arrives after `c1` where two threads discuss 1 defect demonstrably introduced by `c1` (`cause-2`, external discovery, counted once); 1 corrective commit (`c2`) plus 1 pure base merge (`m1`, excluded from work commits); merged at `2027-01-05T13:30:00Z`.

### Synthetic PR-level rows

Matched baseline columns (`original_scope`, `initial_size`, `initial_risk_task_type`, `initial_feedback_volume`, `reviewed_head_alias: h0`, `prior_approval: no`, `initial_reviewers_mix: 1 human`), `non_merged_duration_h: n/a`, and empty `confounders`/`coverage_gaps` columns are omitted for brevity.

| project_key | pr_key | policy | policy_evidence | stratum | pair_id | first_feedback_utc | endpoint_status | endpoint_utc | commits_after_review | optional_fix_commits | rounds | additional_rounds | time_to_merge_h | unrelated_change | unrelated_kind |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| proj-demo | pr-old-01 | old | synced `97b53e6^` note | primary | pair-01 | 2026-12-20T09:00:00Z | merged | 2026-12-20T12:00:00Z | 1 | 0 | 1 | 0 | 3.0 | no | none |
| proj-demo | pr-new-01 | new | synced `97b53e6` note | primary | pair-01 | 2027-01-05T09:00:00Z | merged | 2027-01-05T13:30:00Z | 2 | 1 | 2 | 1 | 4.5 | yes | optional_fix_expansion |

### Synthetic linked batch and cause rows

Constant/empty columns (`project_key: proj-demo`, `review_route`, `reviewer_model_effort: unknown`, `contrib_ref: n/a`, `missing_fields: none`) are omitted for brevity.

| pr_key | source | round_id | start_rev | end_rev | cause_id | severity | optional_label | confirmed | eligible_old | eligible_new | action | automatic | policy_deviation | linked_commits | scope_class | value_class_pre_followup | followup_evidence | discovery_channel |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pr-old-01 | incoming | r1 | h0 | c1 | cause-req | medium | none | yes | auto_fix | auto_fix | fixed | yes | no | c1 | related | n/a | no new defects observed | none |
| pr-old-01 | incoming | r1 | h0 | c1 | cause-opt | low | optional | yes | ask_recommend_fix | auto_fix | asked_declined | no | no | none | n/a | n/a | n/a (not applied) | none |
| pr-new-01 | incoming | r1 | h0 | c1 | cause-1 (2 threads) | low | optional | yes | ask_recommend_fix | auto_fix | fixed | yes | no | c1 | unrelated_optional | low_value | before/after proof: `c1` introduced `cause-2` | external |
| pr-new-01 | incoming | r2 | c1 | c2 | cause-2 (2 threads) | medium | none | yes | auto_fix | auto_fix | fixed | yes | no | c2 (`m1` base merge excl.) | related | n/a | no new defects observed after `c2`; merged cleanly | none |

### Synthetic five-outcome summary

| Metric | Old (`value; n, excl, unk`) | New (`value; n, excl, unk`) | Paired delta (`new - old`) | Notes |
| --- | --- | --- | --- | --- |
| Commits after initial review (`commits/PR`) | `1` (`n=1`, excl `0`, unk `0`) | `2` (`n=1`, excl `0`, unk `0`) | `+1` | `m1` pure base merge excluded; `c1` counted as 1 optional-fix commit |
| Review rounds (`rounds/PR`) | `1` (`n=1`, excl `0`, unk `0`) | `2` (`n=1`, excl `0`, unk `0`) | `+1` | Two threads in `r1` and two threads in `r2` each form one batch |
| Additional rounds (`rounds - 1`) | `0` (`n=1`, excl `0`, unk `0`) | `1` (`n=1`, excl `0`, unk `0`) | `+1` | Second incoming batch followed `c1` |
| Time to merge (`hours/merged PR`) | `3.0` (`n=1`, excl `0`, unk `0`) | `4.5` (`n=1`, excl `0`, unk `0`) | `+1.5` | Wall-clock UTC hours from `09:00` |
| Unrelated changes (`PRs with ≥1 / assessable PRs`) | `0/1` (`n=1`, excl `0`, unk `0`) | `1/1` (`n=1`, excl `0`, unk `0`) | `+100 pp` (`n=1`) | `optional_fix_expansion`: 0 vs 1; `non_nit`: 0 vs 0 |
| Follow-up findings: distinct new verified causes | `0` (`0` low-value fixes; `n=1`, excl `0`, unk `0`) | `1` (`n=1`, excl `0`, unk `0`) | `+1` | `cause-2` deduplicated across two threads (`external`: 1, `internal`: 0) |
| Follow-up findings: affected / assessable low-value fixes | `n/a` (`n=0`, excl `0`, unk `0`) | `1/1` (`n=1`, excl `0`, unk `0`) | **no rate delta** | Empty old denominator is `n/a`, never `0` |

**Synthetic recommendation:** **insufficient evidence** — one fictional pair illustrates the arithmetic only and cannot settle the policy.

## Edge examples and `contributions.py` cross-check

### Edge-case classification rules

| Edge case | How to record and calculate |
| --- | --- |
| **Necessary work outside the diff** | Classify as **related** (not unrelated). Editing files outside the initial diff is a cue, not proof; required tests, caller updates, correctness fixes, and compatibility work belong to the PR's original intent. |
| **Early approval** | An approval-only event does **not** start the observation window. If actionable non-author feedback arrives after approval, start the window at that feedback, set `prior_approval = yes`, and evaluate under the policy in force (PR #77 still auto-fixes confirmed optional items after approval unless an exception applies). |
| **Bot-only status** | Ignore standalone bot quota, rate-limit, queued, or in-progress messages. They neither start the observation window nor add a review round. |
| **Duplicate feedback** | Ignore duplicate deliveries and duplicate threads. Multiple comments awaiting one author response count as **one** incoming batch; multiple threads pointing to one root cause count as **one** cause. |
| **Missing head after rewrite** | If a force-push or rebase leaves reviewed heads unrecoverable or commit ordering ambiguous, record `commits_after_review = unknown`. Do not reconstruct counts from author timestamps alone. |
| **Mixed policy** | If a PR ran rounds under both `97b53e6^` and `97b53e6`, label `policy = mixed`. Exclude it from the primary `old` vs `new` comparison and keep it visible in the reconciliation table. |
| **Declined fix** | Keep the PR in its policy arm (intention-to-treat). Under `old`, declining an asked optional item (`eligible_old` ∈ {`ask_recommend_fix`, `ask_recommend_defer`, `ask`}) stays in the `old` arm (primary arm when primary-eligible) as normal (`policy_deviation = no`), while declining an `eligible_old = auto_fix` item (e.g., a small true nit) sets `policy_deviation = yes`. Under `new`, mark `policy_deviation = yes` **only** when the declined item had `eligible_new = auto_fix`; declining or deferring an item that hit an **ask** exception or one of the three deferral reasons (`eligible_new` ∈ {`ask`, `ask_recommend_defer`}) follows `new` (`policy_deviation = no`). |
| **Open PR at cutoff** | Record `endpoint_status = open` and age at cutoff in `non_merged_duration_h`. Keep eligible for baseline-only 1:1 pairing so stalls stay visible; report endpoint outcomes and partial-exposure counts separately and exclude from completed merged metrics and time-to-merge (partial exposure is not a completed outcome). |
| **Closed-unmerged PR** | Record `endpoint_status = closed_unmerged` and duration to closure in `non_merged_duration_h`. Keep eligible for baseline-only 1:1 pairing so unmerged closures stay visible; report endpoint outcomes and partial-exposure counts separately and exclude from completed merged metrics and time-to-merge. |
| **Skipped self-review** | A skipped self-review (e.g., wording-only row in step 3.2 or unexecuted check) does **not** imply zero defects. Recording `0` follow-up defects requires observed follow-up coverage; otherwise record missing coverage / `unknown`. |

### `contributions.py` replay cross-check

Using the synthetic JSON from `skills/full-review/references/contributions.md`, saving one run record and passing the same file twice to `contributions.py report --runs` confirms that duplicate delivery is counted as a replay, **not** two rounds:

```bash
demo="$(mktemp -d)"
chmod 700 "$demo"
python3 -I skills/full-review/scripts/contributions.py record --dir "$demo" <<'JSON'
{"caller": "standalone", "phase": "initial", "route": "small-other",
 "reviewers": {"ocr": {"state": "skipped", "reason": "small-diff"}, "code-review": {"state": "ok", "model": "sonnet", "effort": "high"}, "security": {"state": "failed", "model": "sonnet", "effort": "high"},
   "context": {"state": "ok", "model": "opus", "effort": "medium", "duration_s": 12.5}, "live": {"state": "note", "model": "sonnet", "effort": "high"}, "codex": {"state": "skipped", "reason": "not-logged-in"}},
 "verify_failed": false, "proof_check_failed": false, "second_look_failed": false, "semgrep": "unknown",
 "findings": [
   {"id": 2, "number": 1, "raised_by": ["code-review", "context"], "severity": "high", "bucket": "main", "verdict": "PROVEN", "regression": "yes"},
   {"id": 1, "number": null, "raised_by": ["context"], "severity": "low", "bucket": "dropped", "verdict": "REFUTED", "regression": "unknown"}]}
JSON
rec=("$demo"/review-*.json)
python3 -I skills/full-review/scripts/contributions.py report --runs "${rec[0]}" "${rec[0]}"
```

Expected headline counts: `Runs: 1`, `Incomplete runs: 1` (because `security` failed), `Replayed runs: 1`, `Merged findings: 2`, `Verified: 1`, `Shared verified: 1`, `Unique verified: 0`, `Refuted: 1` — not two rounds. Because the synthetic record includes PR #82 `model` and `effort` fields, the report also prints **By reviewer model and effort** (omitted fields display `unknown`). Run in a temporary directory outside Git so nothing enters the repo.

## End-to-end reader protocol

Follow these steps when evaluating user-supplied redacted cases:

1. **Create a private workspace outside Git:**
   ```bash
   umask 077
   study_dir="$(mktemp -d)"
   chmod 700 "$study_dir"
   ```
   Copy the five blank worksheet tables into `"$study_dir/worksheet.md"` (`chmod 600`) and fill in Table 1 (window boundaries, cutoff, selection method, and pairing rules) **before** inspecting outcomes.
2. **Ingest only supplied redacted cases.** Do not search private files, read local checkpoints/transcripts/decision logs, or run `round.py gather` or `dump.sh`.
3. **Reconcile counts.** Account for every supplied PR in Table 4 (inclusions, exclusions, strata, matched pairs, unmatched PRs, open/closed-unmerged cases).
4. **Hand-check attributions.** Independently verify at least **one PR per available policy** and **every qualitative attribution** (unrelated-change judgment, pre-follow-up `low_value` classification, and before/after defect attribution).
5. **Compute and report privately.** Produce Table 5 with all five outcomes, `n`, exclusions, `unknown` counts, paired differences/medians, counterexamples, separate strata, and limitations, and deliver the report privately.
6. **If cases are absent or no comparable pair exists:** report **insufficient evidence**, list the exact missing fields and what the user needs to supply (see **What to supply** above), and demonstrate the workflow with the fictional synthetic pair only.
7. **Check Git hygiene:** verify that only this unfilled guide and its fictional example enter Git — never filled tables, key mappings, or real PR data.

## Limitations and rollout

- **Observational limits:** Even with 1:1 matching, differences in CI duration, urgency, merge conflicts, reviewer models/effort, and review route can explain observed churn. Treat results as decision-support evidence, not a causal estimate.
- **Evidence limits:** Live symlinks (`README.md`), replaceable checkpoints, non-joining decision-log keys (`round.py`), and unlinked `contributions.py` runs can leave policy or lineage `unknown`. Report `unknown` and `n/a` transparently rather than imputing zeros.
- **PR #82 compatibility:** PR #82 added `model` and `effort` fields to `contributions.py` after the planning base. There is no code dependency; record them in Table 3 when supplied, otherwise `unknown`.
- **Rollout and revert:** No deployment, migration, or `./sync.sh` resync is needed. Reverting `evals/address-review/README.md` removes only the unfilled guide and does not remove any private worksheets stored outside Git.
