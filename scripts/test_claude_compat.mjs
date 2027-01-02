// Tests for plugins/claude-compat.js with a stand-in for OpenCode's plugin API. Run: node scripts/test_claude_compat.mjs
import assert from "node:assert/strict"
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import test from "node:test"
import { pathToFileURL } from "node:url"

// OpenCode loads .js plugins as ES modules; older Node versions need the data URL for that.
const source = readFileSync(new URL("../plugins/claude-compat.js", import.meta.url))
const { default: plugin } = await import(`data:text/javascript;base64,${source.toString("base64")}`)
const out = (o) => `echo '${JSON.stringify({ hookSpecificOutput: o })}'`

async function load(t, { hooks = {}, settings, agents = {}, model, parentID } = {}) {
  const home = mkdtempSync(join(tmpdir(), "claude-compat-"))
  t.after(() => rmSync(home, { recursive: true }))
  mkdirSync(join(home, "agents"))
  mkdirSync(join(home, "opencode"))
  writeFileSync(join(home, "settings.json"), settings ?? JSON.stringify({ hooks }))
  writeFileSync(join(home, "opencode", "opencode.json"), JSON.stringify({ model }))
  for (const [name, text] of Object.entries(agents)) writeFileSync(join(home, "agents", `${name}.md`), text)
  process.env.CLAUDE_CONFIG_DIR = process.env.XDG_CONFIG_HOME = home

  const on = {}
  const registered = { mine: { description: "the user's own", permissions: [] } }
  const hook = (name, fn) => void (on[name] = fn)
  await plugin.setup({
    tool: { hook },
    permission: { hook },
    session: { hook, get: async () => ({ parentID, location: { directory: home } }) },
    agent: {
      transform: async (fn) =>
        fn({ get: (id) => registered[id], update: (id, edit) => edit((registered[id] ??= { permissions: [] })) }),
    },
  })
  const shell = async (command, rest = {}) => {
    const event = { tool: "shell", id: "c1", sessionID: "s1", agent: "build", input: { command }, ...rest }
    await on["execute.before"](event)
    return event.input.command
  }
  const evaluate = (rest) => {
    const event = { action: "shell", agent: "build", effect: "allow", source: { id: "c1" }, ...rest }
    on.evaluate(event)
    return event
  }
  return { home, on, registered, shell, evaluate }
}

const bash = (...commands) => ({
  PreToolUse: [{ matcher: "Bash", hooks: commands.map((command) => ({ type: "command", command })) }],
})

test("exit 2 and deny block with the hook's reason", async (t) => {
  const exit2 = await load(t, { hooks: bash("echo no way >&2; exit 2") })
  await assert.rejects(exit2.shell("ls"), /no way/)
  const deny = await load(t, { hooks: bash(out({ permissionDecision: "deny", permissionDecisionReason: "denied" })) })
  await assert.rejects(deny.shell("ls"), /denied/)
})

test("ask turns an allowed shell call into a question, for that call only", async (t) => {
  const { shell, evaluate, on } = await load(t, {
    hooks: bash(out({ permissionDecision: "ask", permissionDecisionReason: "sure?" })),
  })
  await shell("ls")
  assert.deepEqual([evaluate().effect, evaluate().message], ["ask", "sure?"])
  assert.equal(evaluate({ effect: "deny" }).effect, "deny")
  assert.equal(evaluate({ source: { id: "other" } }).effect, "allow")
  on["execute.after"]({ id: "c1" })
  assert.equal(evaluate().effect, "allow")
})

test("updatedInput rewrites the command, and every hook sees the original", async (t) => {
  const { shell } = await load(t, {
    hooks: bash(out({ updatedInput: { command: "rtk ls" } }), `grep -q '"command":"ls"' || { echo changed >&2; exit 2; }`),
  })
  assert.equal(await shell("ls"), "rtk ls")
})

test("only matching command hooks run, and a crashed hook lets the command through", async (t) => {
  const block = [{ type: "command", command: "exit 2" }]
  const { shell } = await load(t, {
    hooks: { PreToolUse: [{ matcher: "Edit|Write", hooks: block }, ...bash("exit 1").PreToolUse] },
  })
  assert.equal(await shell("ls"), "ls")
  const all = await load(t, { hooks: { PreToolUse: [{ hooks: block }] } })
  await assert.rejects(all.shell("ls"))
  await all.on["execute.before"]({ tool: "read", input: {} })
})

test("a broken settings.json blocks instead of dropping the guards", async (t) => {
  const { shell } = await load(t, { settings: "{" })
  await assert.rejects(shell("ls"), /can't be read/)
})

test("hooks get the working directory, and agent_id only in a subagent", async (t) => {
  const hooks = bash("cat >&2; exit 2")
  const input = async (o) => {
    const { shell, home } = await load(t, { hooks, ...o })
    mkdirSync(join(home, "sub"))
    const e = await shell("ls", { input: { command: "ls", workdir: "sub" } }).catch((e) => e)
    return { ...JSON.parse(e.message), home }
  }
  const main = await input()
  assert.equal(main.cwd, join(main.home, "sub"))
  assert.equal(main.agent_id, undefined)
  assert.equal((await input({ parentID: "s0" })).agent_id, "s1")
})

test("a prompt hook sees the text and the attached files", async (t) => {
  const hooks = { UserPromptSubmit: [{ hooks: [{ type: "command", command: "grep -q '\\.env' && exit 2 || exit 0" }] }] }
  const { on } = await load(t, { hooks })
  const send = (prompt) => on.prompt({ sessionID: "s1", prompt })
  await send({ text: "hello", files: [{ uri: "data:text/plain,x" }] })
  await assert.rejects(send({ text: "see @.env" }))
  await assert.rejects(send({ text: 'see\n\n<file name=".env">\nA=1\n</file>' }))
  await assert.rejects(send({ text: "see", files: [{ uri: `${pathToFileURL("/a b/.env")}?start=1` }] }))
})

test("agents are registered with their tool limits, which config rules can't reopen", async (t) => {
  const agents = {
    reader: '---\nname: reader\ndescription: "Reads: only"\ntools: Read, mcp__playwright\n---\nRead things.\n',
    free: "---\nname: free\nmodel: sonnet\neffort: high\n---\nDo it.\n",
    mine: "---\nname: mine\ndescription: Claude's\n---\nx\n",
  }
  const { registered, evaluate } = await load(t, { agents, model: "claude-agent/opus#high" })
  assert.deepEqual([registered.reader.description, registered.reader.mode, registered.reader.system],
    ["Reads: only", "subagent", "Read things."])
  const effect = (action, agent = "reader") => evaluate({ action, agent, effect: "ask" }).effect
  for (const a of ["shell", "edit", "skill", "huggingface_search"]) assert.equal(effect(a), "deny", a)
  for (const a of ["read", "playwright_click", "external_directory"]) assert.equal(effect(a), "ask", a)
  assert.equal(effect("shell", "free"), "ask")
  assert.deepEqual(registered.free.model, { providerID: "claude-agent", id: "sonnet", variant: "high" })
  assert.equal(registered.mine.description, "the user's own")
  const other = await load(t, { agents, model: "openai/gpt" })
  assert.equal(other.registered.free.model, undefined)
})
