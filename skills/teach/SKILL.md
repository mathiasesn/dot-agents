---
name: teach
description: "Use for 'teach me this', 'help me really understand X', 'convince me this fixes the cause'. Explains a change, a subsystem or the agent's own choices plainly, so a person actually understands it. Runs how and why and weaves what they find into one explanation, built up diagram by diagram."
argument-hint: "<what to understand>"
metadata:
  author: mathias
  tags: [explanation, code-walkthrough, diagram]
disable-model-invocation: true
---

# Teach

Explain what a thing is, how it works and why it is built that way, in one plain account at the person's pace. The goal is that they understand it. Change nothing.

## 1. Gather

For your own choices in this conversation, skip the steps below and the sibling skills. The record is the conversation: say what you weighed then, and mark reasons you only see now as new.

1. Decide the few things they should walk away understanding. Take them from why they are asking (about to change it, reviewing it, debugging it, new to it) and what they already know. Read both from the conversation; don't quiz them. Skip what they plainly know, and put the depth where their question is.
2. Read enough code to get your bearings, then let the sibling skills do the digging: `../how/SKILL.md` for how it works, `../why/SKILL.md` for why it is that way. They are manual-only, so the Skill tool can't start them: read each file and use it to gather and check the facts. Section 2 below replaces how they present their answers.
   - Note the time before you read any code, as `how` says, so its changed-files check can run at the end.
   - **When the flow runs through, or the PR changes, more than two or three files**, stop reading once you know which files they are. For a PR, list its files before you open its diff. This holds for "convince me" too: check the subagents' findings instead of tracing it all yourself. Start two read-only subagents in the same turn, one with the brief from `how` minus its word limit and one told to follow `why`, and don't trace the code yourself meanwhile.
   - **When it is smaller, or there are no subagents**, do both yourself. For a small change either half can be a sentence.
   - Don't run the code you are explaining, not even on a copy, and tell the subagents the same. If only a run would settle a claim, say it is unverified.
   - If a sibling skill's file is missing, do its part yourself or brief a read-only subagent, and tell the person it was missing.
   - Read the PR discussions as well as the commits before you say the record is silent.
3. Keep `why`'s confidence wording when you blend the two. "The author wrote", "I infer" and "the record doesn't say" are findings, not style. Reword everything else freely.

For "convince me", make the argument testable: the claim, the evidence, and what would show it wrong.

## 2. Explain

- **Smallest complete answer first.** A sentence or two that answers the question. Name the thing the way a senior engineer would say it out loud, then tie it to this case. In a conversation, stop there or after the next layer, and let them respond.
- **Then build up:** the problem it solves, how it works, the deeper reasons, the edge cases. Walk through what happens when someone does the thing (opens a long chat, scrolls up). A list of functions and constants is reference, not teaching.
- **Draw it in steps.** With three or more moving parts, draw a short series where each diagram redraws the last and adds one part: A to B, then B to C, then the way back. One diagram with everything in it is reference. A single simple point needs no diagram. Follow the format rules in `../show-me/SKILL.md`: a terminal shows Mermaid as raw source, so use text diagrams there, each in a ```text block. For something spatial, like layout, overlap or scroll position, make a small HTML page outside the repo, open it and give its full path.
- **Show the real thing** (the diff, the code, output that already exists, such as a CI log) when that lands faster than words.
- **No section headers in the reply.** The steps above are directions to you. Join the layers with plain sentences.
- **Keep it a conversation.** Offer to go deeper or move on, and follow their lead. With nobody there to answer, give the whole explanation and put the offer at the end.

## Wording

- Plain spoken English in normal sentence case, short sentences, no em dashes. Tight, not terse: cut filler, keep the part that makes it click.
- State the mechanism, not a metaphor or a preview of what is coming. Aim for this density: "Virtualization runs in two parts, one for rendering and one for loading from disk. When an item scrolls out past the buffer, both its DOM node and its in-memory data are evicted."
- One name per concept, kept throughout.
- No framing labels ("the key insight", "at its core", "TL;DR"), no "this is the tricky part", no quizzes, no tidy closers.

Reply with the explanation itself, never a report on what you did. When you explained code, end with one line per problem: the changed-files check from `how` listed a path, that check wasn't done, or a sibling skill was missing. Leave out what went fine, and leave all of this out when you explained your own choice.
