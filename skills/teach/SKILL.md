---
name: teach
description: "Explains a change, a subsystem or the agent's own choices plainly, so a person actually understands it. Runs how and why and weaves what they find into one explanation, built up diagram by diagram. Use for 'teach me this', 'help me really understand X', 'convince me this fixes the cause'."
argument-hint: "<what to understand>"
disable-model-invocation: true
---

# Teach

Explain what a thing is, how it works and why it is built that way, in one plain account at the person's pace. The goal is that they understand it. Change nothing.

## 1. Gather

1. Decide the few things they should walk away understanding. Take them from why they are asking (about to change it, reviewing it, debugging it, new to it) and what they already know. Read both from the conversation; don't quiz them. Skip what they plainly know, and put the depth where their question is.
2. Read enough code to get your bearings, then let the sibling skills do the digging: `../how/SKILL.md` for how it works, `../why/SKILL.md` for why it is that way. They are manual-only, so the Skill tool can't start them: read each file and follow it. Run both in parallel for a subsystem. For a small change one may be enough.
3. Keep `why`'s confidence wording when you blend the two. "The author wrote", "I infer" and "the record doesn't say" are findings, not style. Reword everything else freely.

For your own choices in this conversation, the record is the conversation: say what you weighed then, and mark reasons you only see now as new. For "convince me", make the argument testable: the claim, the evidence, and what would show it wrong.

## 2. Explain

- **Smallest complete answer first.** A sentence or two that answers the question. Name the thing the way a senior engineer would say it out loud, then tie it to this case. In a conversation, stop there or after the next layer, and let them respond.
- **Then build up:** the problem it solves, how it works, the deeper reasons, the edge cases. Walk through what happens when someone does the thing (opens a long chat, scrolls up). A list of functions and constants is reference, not teaching.
- **Draw it in steps.** With three or more moving parts, draw a short series where each diagram redraws the last and adds one part: A to B, then B to C, then the way back. One diagram with everything in it is reference. A single simple point needs no diagram. Follow the format rules in `../show-me/SKILL.md`: a terminal shows Mermaid as raw source, so use text diagrams there. For something spatial, like layout, overlap or scroll position, make a small HTML page.
- **Show the real thing** (the diff, the code, a run) when that lands faster than words.
- **Keep it a conversation.** Offer to go deeper or move on, and follow their lead. With nobody there to answer, give the whole explanation and put the offer at the end.

## Wording

- Plain spoken English in normal sentence case, short sentences, no em dashes. Tight, not terse: cut filler, keep the part that makes it click.
- State the mechanism, not a metaphor or a preview of what is coming. Aim for this density: "Virtualization runs in two parts, one for rendering and one for loading from disk. When an item scrolls out past the buffer, both its DOM node and its in-memory data are evicted."
- One name per concept, kept throughout.
- No framing labels ("the key insight", "at its core", "TL;DR"), no "this is the tricky part", no quizzes, no tidy closers. These steps are directions to you, so don't print them as headers.

Reply with the explanation itself, never a report on what you did.
