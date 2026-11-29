---
name: show-me
description: Draw the current topic as diagrams, code sketches or an HTML page, as plain text in a terminal and as Mermaid where it renders. Use for /show-me, "show me", "draw", "diagram" or "visualize".
version: 1.1.0
metadata:
  author: mathias
  tags: [diagram, visualization, explanation, mermaid]
disable-model-invocation: true
---

# Show Me

## Purpose

Help the user understand the current topic of conversation visually. Skip the preamble and keep prose brief. Pick the smallest view that makes the key point clear, in a format that renders where the user will read it.

## Prerequisites

- A topic in the conversation: code, a flow, a design or a discussion point. If there is none, ask what to show.
- Real names from the code (functions, files, components, services). Read the code first rather than guessing them.

## Instructions

### 1. Pick the format for the surface

Decide by where the diagram will be read, not where it is written:

| Read in | Format |
| --- | --- |
| Claude Code terminal (CLI): your replies are shown in a terminal | Text diagrams in ```text blocks. The terminal shows Mermaid as raw source. |
| Claude Code desktop, web or IDE chat | Text diagrams, unless the user says their view renders Mermaid. |
| A file or post that renders Mermaid: GitHub PR, issue or comment body, a committed `.md` doc, claude.ai or Claude app chat | ```mermaid blocks. |
| An HTML page you write | Mermaid via `mermaid.js`, or inline SVG. |
| Both: a draft for a Mermaid surface (PR description, comment) that you paste in a terminal reply first | ```mermaid in the draft file. In your reply, show the same diagram as a ```text block in its place, and say the posted version uses Mermaid. |

The user's explicit request ("as Mermaid", "plain text") wins. When unsure, use text: it reads correctly everywhere.

### 2. Pick the view

- Logic or an algorithm: pseudocode.

```text
on(save)
  if content is unchanged
    return cached result
  write new content
  return fresh result
```

- Runtime control flow: a call tree.

```text
submitForm
  createSession
    persistPrompt
    launchAgent
  navigateToSession
```

- UI structure: a component tree, with the state and module boundaries that matter.

```tsx
<SessionPage> (apps/example/src/routes/session.tsx)
  useSessionEvents()
  <SessionToolbar>
    <RunSkillButton> (packages/ui)
```

- File responsibility or a broad refactor: a shallow file tree.

```text
src/
├── commands/       # parses user actions
├── sessions/       # owns session state
└── transport/      # sends API requests
```

- Interaction or data flow across components or processes: a sequence diagram.
- Branching control flow or a state machine: a flow or state diagram.
- What a change would add, move, split or remove (files, calls, components, states), even if it isn't made yet: a ```diff of the view above, with `-` for what goes, `+` for what comes and unchanged context. Not the target tree alone.
- A visual UI, layout, state comparison or concept too dense for a diagram: one focused HTML file.

### 3. Draw it

**Sequence diagram, text**: one column per participant, time going down, `──>` for a call, `<╌╌` for a reply.

```text
User          UI                Daemon
 │ choose cmd  │                  │
 │────────────>│ expanded prompt  │
 │             │─────────────────>│
 │             │   stream result  │
 │             │<╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌│
```

**Sequence diagram, Mermaid**:

```mermaid
sequenceDiagram
  User->>UI: choose cmd
  UI->>Daemon: expanded prompt
  Daemon-->>UI: stream result
```

**Flow, text**:

```text
┌────────┐ save ┌───────────┐  no  ┌───────────────┐
│ editing│─────>│ unchanged?│─────>│ write content │
└────────┘      └─────┬─────┘      └───────┬───────┘
                  yes │                    │
                      v                    v
              ┌──────────────┐     ┌──────────────┐
              │ return cached│     │ return fresh │
              └──────────────┘     └──────────────┘
```

**Flow, Mermaid** (`stateDiagram-v2` for a state machine):

```mermaid
flowchart LR
  editing -- save --> unchanged{unchanged?}
  unchanged -- yes --> cached[return cached]
  unchanged -- no --> write[write content] --> fresh[return fresh]
```

Rules for both formats:
- Label each arrow with the call, message or condition, and name participants with real names from the code.
- At most about 6 participants or 8 boxes. If it needs more, split it into two diagrams or use HTML.

Text only:
- Fence every diagram as ```text (a diff as ```diff), also when the reply is saved to a file. Never an indented or unfenced block. Never ```mermaid, PlantUML or Graphviz.
- Lines within 80 columns, only ASCII and box-drawing characters (`│ ─ ┌ ┐ └ ┘ ├ ┤ ┬ ┴ ┼`, `>` `<` `v` `^` as arrowheads). No emoji, CJK or other wide characters: they break the alignment.

Mermaid only:
- Use `flowchart`, `sequenceDiagram` or `stateDiagram-v2`.
- Quote labels that hold `()`, `:`, `/` or `"`, e.g. `A["save()"]`.
- Never use Mermaid in a terminal reply.

**Diffs**: match the diff shape to the topic. For a component change:

```diff
 <SessionPage>
   useSessionEvents()
   <SessionToolbar>
+    <RunSkillButton />
```

For a file layout, call tree or control flow, diff the same tree or pseudocode shape:

```diff
 submitForm
   createSession
     persistPrompt
+    expandSkillMention
     launchAgent
```

Show the whole block instead when most of it is new, when leaving out context would hide ownership or order, or when the user needs a target shape to copy.

**HTML**: write one focused file, a diagram, an infographic or a short slide deck. Match the product's colors, type, spacing and components; use real labels and data; support desktop and mobile. Then open it: `xdg-open path/to/show-me-<topic>.html` on Linux, `open …` on macOS.

### 4. Place it

Put each visual next to the short text it supports. Keep only the calls, files, props, states and boundaries needed for the user's current question, or for the options in the current discussion point. Use one view, sometimes several, rarely all. Don't overwhelm the user.

## Examples

- In the Claude Code terminal, "/show-me how a save reaches the DB" gives a short text sequence diagram `Editor → API → Store → Postgres`, with real function names on the arrows.
- "/show-me the retry logic, for the PR description" gives a ```mermaid flowchart, because GitHub renders it.
- "/show-me what this refactor moves" gives a `diff` of the file tree.

## Limitations

- Text diagrams stop being readable past about 6 columns or 80 characters wide. Split them or switch to HTML.
- Not every Mermaid renderer supports every diagram type. Stick to the three listed.
- `xdg-open` and `open` need a desktop session. On a headless or remote box, give the path instead.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| The user sees raw `sequenceDiagram` source | Mermaid went to the terminal. Redraw it as text. |
| Text columns are misaligned | A wide character (emoji, CJK, `→` in some fonts) or a tab. Use ASCII and box-drawing characters and spaces only. |
| The Mermaid block fails to render | Quote labels with special characters and check the diagram type keyword. |
| The diagram doesn't answer the question | Cut it to the participants and steps the question is about. |
