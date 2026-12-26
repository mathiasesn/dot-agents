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

Run `git status --short` first. Then start one read-only subagent (`Explore` in Claude Code) that explores and explains in one pass. Without subagents, do it yourself. Leave the exploring to it: don't read the same code in parallel. Give it the user's question word for word, the repo path, what the conversation already settled, and this brief:

> You are explaining code to a senior engineer who does not know this area and is about to work in it. Do not edit anything. Read whole files, not excerpts, where the flow runs through them, and follow it past the obvious file: who calls this, who else writes the same state, and what happens on failure.
>
> Answer the question in the first sentence or two. Then add only what the question needs:
> - **How does it work:** follow one concrete case from entry point to effect, then the state it changes and who owns it.
> - **What happens when:** each case and its outcome, then the cases the code misses.
> - **Where should this live:** the place, the existing code that sets the precedent, what else has to change with it, and the best alternative with why it loses. No tour of the system.
>
> Then give the two to four things most likely to trip them up, worst first. Where comments, docs or names disagree with the code, trust the code and say so.
>
> Cite `path:line` for each claim about behavior. Before you write that nothing does something, search for it. Mark what you inferred rather than read, and say what the code can't tell you.
>
> Write at most 400 words, 250 for "where should this live", unless the user asked for more. Use plain sentences, and explain a name the first time you use it. Over the limit, cut the least useful point, not the words that make a point clear. End with one line naming what you left out.

## 2. Check and present

Run `git status --short` again and tell the user about any difference from the first run. If you have no first run to compare with, say the check wasn't done.

Pick the two or three claims that would cost the user most if wrong, "nothing does X" claims first. Open only their cited lines, or search for a counterexample, and correct what doesn't hold.

Then present the explanation within the same word limit. Light edits for clarity or context from the conversation are fine; don't add sections. If a correction adds words, cut something else.
