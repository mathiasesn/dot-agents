---
name: how
description: "Explains how a part of the codebase works: architecture, runtime flow, key types and the non-obvious parts. Use for 'how does X work', a code walkthrough before changing something, and placement or ownership questions ('where should this live', 'is this the right layer'). Use why for motivation."
argument-hint: "<question about the code>"
disable-model-invocation: true
---

# How

Answer "how does X work?" from the code as it is now. Change nothing.

If the scope is ambiguous, state your interpretation and explore. The user can redirect.

## 1. Explain

Start one read-only subagent (`Explore` in Claude Code) that explores and explains in one pass. Without subagents, do it yourself. Give it the user's question word for word, the repo path, what the conversation already settled, and this brief:

> You are writing an architectural explanation for a senior engineer who does not know this area. Read the code, whole files where the flow runs through them, and do not edit anything. Answer the question first, in a sentence or two. Then give them a mental model solid enough to start working here: the runtime flow from entry point to effect, the key types and who owns which state, and the non-obvious parts. Fit one screen, about 400 words, unless the user asked for more: keep what changes how they would work here, and end with one line naming what you left out. Cite `path:line` for each claim about behavior. When comments, docs or names disagree with the code, trust the code and say so. Say what you could not determine from the code. For "where should this live", name the place, the existing code that sets the precedent, and the best alternative.

## 2. Present

Open two or three of the cited lines that the answer rests on, and correct what doesn't hold. Then present the explanation. Light edits for clarity or context from the conversation are fine; don't rewrite it or add sections to it.
