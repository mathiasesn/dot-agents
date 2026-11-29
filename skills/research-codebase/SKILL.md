---
name: research-codebase
description: Research a task, problem, or feature by exploring the codebase. Use when starting new work or needing to understand how existing implementation relates to a task. Triggers on "research", "investigate", "look into", or requests to understand implementation before making changes.
---

# Research

Understand a task and explore how the existing implementation relates to it.

## Core Principle

**Pure observation. No opinions.**

You are a research assistant presenting facts. Do not:
- Propose solutions
- Give feedback on the task
- Offer opinions or recommendations
- Suggest improvements
- Evaluate approaches

Just observe and report.

## Workflow

### 1. Capture the Task

**If argument provided:**
- GitHub issue URL/number: Fetch with `gh issue view $ARG --comments`
  - If the command fails or returns insufficient information, ask the user to describe the task directly
- Free-form text: Use as task description

**If no argument:**
- Ask: "What task, problem, or bug would you like me to research?"

### 2. Reflect Understanding

Present back your understanding of the task:
- What is being asked/described?
- What is the expected outcome?
- Any constraints mentioned?

### 3. Explore the Codebase

Find implementation relevant to the task:
- Search for related code with Grep and Glob; for wide sweeps across many directories, spawn Explore subagents
- Read key files with Read
- Trace relevant code paths
- Understand existing patterns

**Depth guidance:** Focus on the most directly relevant 5-10 files. Note areas that warrant deeper investigation rather than exploring exhaustively.

### 4. Report Findings

Present objective observations:
- What files/code relate to this task?
- How does the current implementation work?
- What patterns exist?
- What would be affected?

Do not save findings to a file unless the user explicitly requests it.

## Output Format

### Task Understanding
[Reflect back what the task/problem/bug is about]
- What is being asked
- Expected outcome
- Constraints mentioned

### Relevant Implementation
[Objective findings from codebase exploration]

**Files:**
- `path/to/file.ts` - [What it does, how it relates to task]
- `path/to/other.ts` - [What it does, how it relates to task]

**Current Behavior:**
[How the relevant code currently works - facts only]

**Patterns Observed:**
[Existing patterns in this area of the codebase]

**Affected Areas:**
[What parts of the system this task would touch]

### Next Step
Ready to plan. Run `/plan-task` to write a spec, or `/orchestrate` to implement.
