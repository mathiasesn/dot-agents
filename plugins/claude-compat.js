// OpenCode 2 plugin: run the Claude Code hooks from ~/.claude/settings.json on OpenCode's shell
// tool and prompts, and register the subagents in ~/.claude/agents. Both are read live, so there
// is no second copy to keep in step.
//
// Same rules as Claude Code: exit 2 or "deny" blocks, "ask" asks, updatedInput rewrites (rtk), and
// any other failure of a hook lets the command through.
// Limits: `opencode --auto` approves an "ask" without showing it. Only command hooks for Bash and
// UserPromptSubmit run, and a hook's systemMessage is not shown.
import { spawn } from "node:child_process"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"

const claudeDir = () => process.env.CLAUDE_CONFIG_DIR || path.join(os.homedir(), ".claude")

// Every OpenCode action a Claude agent's `tools` list can leave out, with the tools that grant it.
const ACTIONS = {
  read: ["Read"],
  edit: ["Edit", "Write", "NotebookEdit"],
  shell: ["Bash"],
  glob: ["Glob"],
  grep: ["Grep"],
  skill: ["Skill"],
  subagent: ["Agent", "Task"],
  webfetch: ["WebFetch"],
  websearch: ["WebSearch"],
  question: ["AskUserQuestion"],
}

function hookCommands(event, tool) {
  const file = path.join(claudeDir(), "settings.json")
  if (!fs.existsSync(file)) return []
  let settings
  try {
    settings = JSON.parse(fs.readFileSync(file, "utf8"))
  } catch (e) {
    throw new Error(`Blocked: the guard hooks in ${file} can't be read: ${e.message}`)
  }
  if (settings.disableAllHooks) return []
  return (settings.hooks?.[event] ?? [])
    .filter(({ matcher }) => !tool || !matcher || matcher === "*" || new RegExp(`^(?:${matcher})$`).test(tool))
    .flatMap((entry) => entry.hooks ?? [])
    .filter((hook) => hook.type === "command")
}

function run({ command, timeout = 60 }, input) {
  return new Promise((resolve) => {
    const child = spawn("sh", ["-c", command], { cwd: input.cwd, timeout: timeout * 1000 })
    let stdout = ""
    let stderr = ""
    child.stdout.on("data", (d) => (stdout += d))
    child.stderr.on("data", (d) => (stderr += d))
    child.stdin.on("error", () => {}) // The hook may exit without reading its input.
    child.on("error", (e) => resolve({ code: null, stdout, stderr: String(e) }))
    child.on("close", (code) => resolve({ code, stdout, stderr }))
    child.stdin.end(JSON.stringify(input))
  })
}

// Run every hook on the same input. Throws when one blocks.
async function runHooks(input) {
  const hooks = hookCommands(input.hook_event_name, input.tool_name)
  const results = await Promise.all(hooks.map((hook) => run(hook, input)))
  const asks = []
  let command
  for (const { code, stdout, stderr } of results) {
    if (code === 2) throw new Error(stderr.trim() || "Blocked by a Claude Code hook")
    if (code !== 0) continue
    let out
    try {
      out = JSON.parse(stdout)
    } catch {
      continue // Plain text, not a decision.
    }
    const decision = out?.hookSpecificOutput ?? {}
    const reason = decision.permissionDecisionReason || out?.reason || "A Claude Code hook"
    if (decision.permissionDecision === "deny" || out?.decision === "block") throw new Error(reason)
    if (decision.permissionDecision === "ask") asks.push(reason)
    command = decision.updatedInput?.command ?? command
  }
  return { ask: asks.join("\n\n"), command }
}

function parseAgent(file) {
  const [, head, body] = fs.readFileSync(file, "utf8").match(/^---\n([\s\S]*?)\n---\n([\s\S]*)$/) ?? []
  if (!head) return
  const fields = {}
  for (const line of head.split("\n")) {
    const [, key, value] = line.match(/^([\w-]+):\s*(.*)$/) ?? []
    if (key) fields[key] = value.replace(/^(["'])(.*)\1$/, "$2")
  }
  return { ...fields, id: fields.name || path.basename(file, ".md"), body: body.trim() }
}

function readAgents() {
  const dir = path.join(claudeDir(), "agents")
  if (!fs.existsSync(dir)) return []
  return fs.readdirSync(dir).filter((f) => f.endsWith(".md")).flatMap((f) => {
    try {
      return parseAgent(path.join(dir, f)) ?? []
    } catch (e) {
      console.warn(`[claude-compat] skipped agent ${f}: ${e.message}`)
      return []
    }
  })
}

// The rules for an agent's `tools` list. Apart from MCP they only deny: the last matching rule wins,
// so an "allow" for shell or read would undo the user's own "ask" rules.
function limits(tools) {
  if (!tools) return []
  const granted = tools.split(/[\s,[\]]+/).filter(Boolean)
  const rule = (action, effect) => ({ action, resource: "*", effect })
  const servers = new Set(granted.flatMap((t) => t.match(/^mcp__(.+?)(?:__.*)?$/)?.[1] ?? []))
  return [
    ...Object.keys(ACTIONS).filter((a) => !ACTIONS[a].some((n) => granted.includes(n))).map((a) => rule(a, "deny")),
    // MCP tools are named <server>_<tool>. external_directory matches that too, but is no MCP tool.
    rule("*_*", "deny"),
    rule("external_directory", "allow"),
    ...[...servers].map((s) => rule(`${s}_*`, "allow")),
  ]
}

function denied(rules, action) {
  const matches = (r) => (r.action.includes("*") ? new RegExp(`^${r.action.replaceAll("*", ".*")}$`).test(action) : r.action === action)
  return rules.findLast(matches)?.effect === "deny"
}

// Claude's aliases (sonnet, opus) only exist under OpenCode's claude-agent provider. With another
// default model the agent inherits the model of the session that starts it.
function agentModel({ model, effort }) {
  if (!model || model === "inherit") return
  const config = process.env.XDG_CONFIG_HOME || path.join(os.homedir(), ".config")
  try {
    const { model: main } = JSON.parse(fs.readFileSync(path.join(config, "opencode", "opencode.json"), "utf8"))
    if (!main.startsWith("claude-agent/")) return
  } catch {
    return
  }
  return { providerID: "claude-agent", id: model, ...(effort && { variant: effort }) }
}

export default {
  id: "claude-compat",

  async setup(ctx) {
    const asks = new Map() // tool call id -> why a hook wants the user to confirm it
    const agentLimits = new Map() // agent id -> the rules from its `tools` list

    await ctx.tool.hook("execute.before", async (event) => {
      if (event.tool !== "shell") return
      const session = await ctx.session.get({ sessionID: event.sessionID })
      const { ask, command } = await runHooks({
        session_id: event.sessionID,
        hook_event_name: "PreToolUse",
        tool_name: "Bash",
        tool_input: { ...event.input },
        cwd: path.resolve(session.location.directory, event.input.workdir || "."),
        // Hooks tell a subagent from the main session by this field.
        ...(session.parentID && { agent_id: event.sessionID, agent_type: event.agent }),
      })
      if (ask) asks.set(event.id, ask)
      if (command) event.input.command = command
    })

    await ctx.permission.hook("evaluate", (event) => {
      // OpenCode puts the user's config rules after the agent's, so an "ask" there can reopen a denied tool.
      if (denied(agentLimits.get(event.agent) ?? [], event.action)) {
        event.effect = "deny"
        event.message = `The ${event.agent} agent may not use ${event.action}`
        return
      }
      const ask = event.action === "shell" && asks.get(event.source?.id)
      if (!ask || event.effect === "deny") return
      event.effect = "ask"
      event.message = ask
    })

    await ctx.tool.hook("execute.after", (event) => {
      asks.delete(event.id)
    })

    await ctx.session.hook("prompt", async (event) => {
      const { text, files = [] } = event.prompt
      const attached = [
        ...files.filter((f) => f.uri?.startsWith("file:")).map((f) => fileURLToPath(f.uri.replace(/[?#].*$/, ""))),
        // `opencode run --file` pastes the file into the text instead.
        ...[...text.matchAll(/^<file name="([^"]+)">$/gm)].map((m) => m[1]),
      ]
      const session = await ctx.session.get({ sessionID: event.sessionID })
      await runHooks({
        session_id: event.sessionID,
        hook_event_name: "UserPromptSubmit",
        cwd: session.location.directory,
        prompt: [text, ...attached.map((f) => `@"${f}"`)].join("\n"),
      })
    })

    await ctx.agent.transform((editor) => {
      for (const agent of readAgents()) {
        if (editor.get(agent.id)) continue // The user's own OpenCode agent wins.
        editor.update(agent.id, (draft) => {
          draft.description = agent.description
          draft.mode = "subagent"
          draft.system = agent.body
          const model = agentModel(agent)
          if (model) draft.model = model
          const rules = limits(agent.tools)
          agentLimits.set(agent.id, rules)
          draft.permissions.push(...rules)
        })
      }
    })
  },
}
