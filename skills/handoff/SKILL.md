---
name: handoff
description: Compact the current conversation into a handoff document for another agent to pick up. Use when the user says "handoff", "hand this off", "continue in a new session", or the context is nearly full.
argument-hint: "What will the next session be used for?"
---

# Handoff

Write a handoff document summarising the current conversation so a fresh agent can continue the work. Save it as `handoff-<slug>-<YYYY-MM-DD>.md` in the session scratchpad directory, or `${TMPDIR:-/tmp}` if there is none - not the current workspace.

Include a "suggested skills" section in the document, naming only skills or commands that are available in this session.

Do not duplicate content already captured in other artifacts (PRDs, specs, plans, ADRs, issues, commits, diffs). Reference them by absolute path or URL instead.

If the work has a PR, issues or Jira tickets (named in the conversation, or the open PR and Jira key of the current branch), collect them as described in `~/.claude/TASK-CONTEXT.md` before writing. Link them, and list what is still open there that the conversation has not dealt with: unresolved review threads, unanswered comments and unmet acceptance criteria, each with its URL and author.

Mark anything you have not verified in this session as unverified.

Redact any sensitive information, such as API keys, passwords, or personally identifiable information.

If the user passed arguments, treat them as a description of what the next session will focus on and tailor the doc accordingly.

End your reply with one line the user can paste as the first message of the next session, in a code block, with no trailing punctuation after the path, e.g. `/plan-task <focus>. Read the handoff at <absolute path>`. Start it with the slash command the next session should run, if any.
