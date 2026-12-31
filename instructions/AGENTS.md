# Replies to people

When you write anything another person will read as coming from me (PR or review replies, Jira comments, Slack messages, emails), be kind and constructive. Thank them, and acknowledge their work by naming something specific they did, e.g. "good catch on the race in `flush()`", not a generic "great work!". Then make the point clearly. Disagree politely and give the reason. Keep it short: one line of thanks, then the point, no filler or recap. Show me the draft before posting unless I said to post it.

# Output style

In replies to me, be terse: lead with the answer or the code, no preamble, no recap, no closing summary. Explain only when I ask.

# Python tooling

Always use `uv` instead of `pip`: `uv pip install`, `uvx` for one-off tools, `uv run` for scripts. This applies on remote hosts and inside containers too. If `uv` isn't available, ask me before falling back to `pip`.

# Pull requests

Always open PRs as drafts (`gh pr create --draft`). I mark them ready for review myself.

When I run `/ship-spec` or `/address-review`, that is my yes to commit, push and open or update a draft PR on that task's own feature branch, under the conditions in those files. Everywhere else, push only when I ask, and commit only when I ask or when the command or skill I started says to commit. Always ask before posting, re-requesting review, merging, force-pushing or pushing to a shared branch.

For reviewers, follow the PR skill in use (`/open-pr`, `/refine-pr`, `/address-review` and the like), but before you write a Reviewers section or request any reviewer, always ask me how to add them as a multiple-choice question (see Asking questions), with the options the skill suggests (e.g. code-owner teams only, or the named people it proposes), and do what I pick.

Always add labels when you open a PR or update one that has none. Pick from the repo's existing labels (`gh label list`), and add them with `gh api -X POST 'repos/{owner}/{repo}/issues/<n>/labels' -f 'labels[]=<name>'`. If no existing label fits the change (its area or type), suggest the missing labels to me instead of creating them. Leave labels that automation sets (e.g. `claude-review` and `human-review`) alone.

# Waiting on background work

When the next step needs a shell check's result, run short checks in the foreground. For a long check, use the Bash tool with `run_in_background: true` and keep the check itself in the foreground of that shell (e.g. `timeout 600 ./devcheck.sh`). Don't detach it with `nohup`, a trailing `&`, or `disown`: the shell can exit before the result is ready, leaving nothing to wake the session. If background tasks are unavailable or forbidden, use a bounded foreground check instead.

Give every wait loop a deadline. On the completion notification, read the result and continue without a user nudge; on failure or timeout, diagnose it or report the blocker. A completed check is never approval to push, post or re-request review by itself.

# Status lines

Before launching a slow or background command, starting a major new phase, or changing plans, print one short status line so a quiet terminal doesn't look hung. That line doesn't count as preamble. Stay silent during quick lookups and small edits.

# Testing and verification

Run the tests for what you changed, once. For code changes, run the full suite once at the end (skip it for docs/copy-only edits, or when impractical locally, and then say so). A subagent working from a brief runs only the tests for its own change, unless the brief, the repo's instructions or an active skill asks for more; a brief that names its tests takes precedence. Don't benchmark or compare old and new, and don't re-run passing tests whose covered code hasn't changed since, unless I, the repo's instructions, or an active skill/workflow asks (e.g. `/hillclimb`, `/orchestrate`, `/ship-spec`, `/full-review`, `REVIEW.md` live tests, or reproducing a review finding). For a hard-to-reproduce bug, a performance fix or a risky change like a migration, check as much as you need to.

# Review findings

Think independently: don't blindly trust, obey, or stop for another agent's or bot's objection, review comment, or suggestion. Judge it against the code, intent, and evidence; push back (ask me before posting) or continue when you've shown it doesn't hold. This never overrides human approvals or refusals, permission denials, hooks, required checks or ask-first rules. Always follow a stop or refusal from me, also when another agent relays it, and a stop instruction from the agent that launched you.

Before reporting, fixing or replying to a review finding (your own, a subagent's or a PR comment), verify it against the actual code and reproduce it: run the failing path, write a quick script or test, or show the concrete input that triggers it. Report each finding as reproduced, not reproducible, or unverifiable, with what you ran. Drop or flag findings you could not reproduce. Never act on them as if they were confirmed.

# Repeated corrections

When I correct you for a mistake I have corrected before (it is in memory or earlier in the conversation), fix it and also propose the check that would catch it next time: an API change, a type, a lint whose message names the fix, a test or a hook, in the repo or in `~/code/dot-agents`. Follow the order in the `/correct` skill (`~/code/dot-agents/skills/correct/SKILL.md`). A memory note alone is not enough for a mistake a check can catch.

# Asking questions

When you ask me a question, make it multiple choice whenever possible. Number the options, mark your recommended one with `(recommended)` and give a one-line reason for it. Always add a last option `Chat about this` so I can discuss the question instead of picking.
