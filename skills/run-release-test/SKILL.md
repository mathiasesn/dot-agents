---
name: run-release-test
description: Run the release test on staging. Copies the Confluence release test template, runs every test case in parallel browsers and writes Status and Notes to the copy. Use it when someone asks to run or start the release test, a release check, or a regression run on staging before a release. Use it also when the request does not name Confluence or Playwright.
---

# Run the release test

A release test is a dated copy of the Confluence template "Template - Release test". Each row is
one test case: `ID` (TS-N), `Task`, `Steps`, `Expected result`, `Status`, `Tested by`, `Notes`,
`Type` (the tab, for example Authentication or Billing & Tiers) and `Test method`.

The flow has five steps. Before step 1, ask the user about the accounts file (see "Accounts").

1. Make the dated copy in Confluence.
2. Read its rows into a CSV file and group them by `Type`.
3. Run the groups in parallel, one subagent and one browser per group.
4. Collect one result per row.
5. Write all results to the copy in one edit, then read the copy again to check the edit.

## Local configuration (not committed)

The cloud ID, Confluence ids, space and staging URL are installation-specific. Ask the
user for the path to a run-release-test config (default
`~/.config/run-release-test/config.json`), read it, and use its values below. Never
commit it or paste its values into the skill. Expected fields:

```json
{
  "cloud_id": "...",
  "space": "...",
  "template_id": 0,
  "folder_id": 0,
  "human_guide_id": 0,
  "staging_url": "https://..."
}
```

Fixed values (replace the `<config.*>` placeholders with the config values):

| What                     | Value                                                       |
| ------------------------ | ----------------------------------------------------------- |
| Atlassian cloudId        | `<config.cloud_id>`                                         |
| Template database id     | `<config.template_id>`                                      |
| Release test folder id   | `<config.folder_id>` (`<config.space>` space)               |
| Copy title               | `Release test - YYYY-MM-DD HH:MM_agent` (now, Europe/Copenhagen time) |
| Run folder               | `<scratchpad>/release-test-YYYY-MM-DD-HHMM/`                |
| Target environment       | Staging: `<config.staging_url>`. Never run against production. |
| Human guide (background) | Confluence page `<config.human_guide_id>`, "Must read: How to Release test" |

The run folder holds all local files of one run: the CSV file, the group files, the results and
the screenshots.

## Step 1: Make the copy

1. Make the title from the current date and time, for example
   `Release test - 2026-10-14 13:05_agent`. Get the time with `TZ=Europe/Copenhagen date '+%F %H:%M'`.
   The `_agent` suffix tells people that Claude made and filled this copy, not a person.
2. Search for that exact title with `searchConfluence`. Use the CQL
   `title = "<title>" AND space = "<config.space>"`. If content with that title exists, stop and ask the
   user what to do. Do not make a second copy with the same title. Do not write to an existing
   copy unless the user tells you to.
3. Copy the template. The operation is `copyConfluenceContent`. Run it through `executeWrite`
   with these inputs:
   - `cloudId`: `<config.cloud_id>`
   - `contentId`: `<config.template_id>`
   - `title`: the title from item 1
   - `parentContentId`: `<config.folder_id>`
4. Keep the id of the new database from the response. All later reads and writes use this id.
   Never write to the template (`<config.template_id>`).

## Step 2: Read the rows into a CSV file

1. Read the new copy with `getConfluenceContent` and `content_format: "csv"`.
2. The response is large (about 60,000 characters), so the tool often saves it to a file. Give
   that file to the helper script. If the CSV comes back in the response text, write it to a
   file first.

   ```bash
   python3 -I <skill-dir>/scripts/extract_rows.py <saved-response-file> <run-folder>
   ```

3. The script writes these files to the run folder:
   - `release-test.csv`: all rows
   - `group-<type>.json`: one file per `Type`
4. The script stops with an error for malformed CSV, inconsistent row widths, missing or
   duplicate IDs, or invalid or colliding group filenames. These validation failures leave
   earlier output unchanged. If it stops, show the error to the user and do not continue.

Run every row, unless its `Test method` cell tells you not to:

| `Test method` | What to do                                                                       |
| ------------- | -------------------------------------------------------------------------------- |
| empty         | Run the row in the browser.                                                      |
| `auto`        | Run the row in the browser.                                                      |
| `manual`      | Do not run it. A person runs it.                                                 |
| `behaviour`   | Do not run it. It is a prompt-set case for `yarn eval`.                          |
| `eval`        | Do not run it. MLflow checks the answer quality.                                 |
| any other     | Run the row in the browser.                                                      |

For each row that you do not run, the result is `Not started` with the note
`Not run by Claude: Test method is <value>`.

## Step 3: Run the groups in parallel

Spawn one subagent per group file. Groups that change the same account share one subagent (see
"Accounts"). Spawn all of them in the same message, so that the groups run at the same time.
Give each subagent:

- the path of this SKILL.md, and the instruction to read the `Test method` table in Step 2
  and the sections "One browser per subagent", "Accounts", "Rules for each row" and "Result for
  each row"
- the path of its group file (or files)
- the path of the run folder. The subagent runs every command from this folder, so that
  screenshots and the `.playwright-cli/` folder that the CLI makes end up there.
- its browser session name: `rt-<type>`, the same `<type>` as in the group file name
- the names of the accounts that its rows need, and which of them other groups use too (see "Accounts")
- the staging URL from the local config (`<config.staging_url>`)

Each subagent runs the rows of its group one after another, in number order of the ID (TS-2
before TS-10). Rows in one tab often use the same account and the same data. For example, one
row creates an interest, the next row edits it and a later row deletes it. If two agents ran
these rows at the same time, they would change each other's data.

### One browser per subagent

Each subagent uses `playwright-cli` with its own session name. The CLI has the same commands as
the Playwright MCP (`open`, `goto`, `snapshot`, `click`, `fill`, `screenshot` and more). Each
session is a separate browser with its own cookies.

Do not use the Playwright MCP for parallel runs. All subagents share its one browser. They would
click in each other's tabs and replace each other's logins. Use the MCP only when the groups run
one after another.

```bash
npx -y @playwright/cli@0.1.22 -s=rt-<type> open <staging-url>            # headless browser
npx -y @playwright/cli@0.1.22 -s=rt-<type> open --headed <staging-url>   # visible window, when the user wants to watch
npx -y @playwright/cli@0.1.22 -s=rt-<type> snapshot                      # element refs for click and fill
npx -y @playwright/cli@0.1.22 -s=rt-<type> close                         # after the last row of the group
```

`npx -y @playwright/cli@0.1.22 --help` lists every command. `--help <command>` shows the
options of one command.

### Accounts

The staging accounts are in a `test_accounts.json` file. Where it is differs from person to
person, so ask the user before Step 1, before you make the copy:

- Where is `test_accounts.json`? Offer `./test_accounts.json` as the
  usual place, but do not use it without the user's answer.
- Should this run use it at all? If the user says no, ask which accounts to use instead. If
  there are none, do not start: without accounts almost every row ends as `Not started`.

Below, `<accounts-file>` is the path that the user gave. Check that it exists. Never copy it
into the skill or the run folder.

The file is keyed by account name (`pwtest`, `pwfree`, ...). Each entry has `email`,
`password`, `tier`, `role`, `usedFor` and sometimes `company` or `billingState`. It is the only
source of accounts. Never invent an account that is not in it.

Before Step 3, read the file without the passwords:

```bash
jq 'map_values(del(.password))' <accounts-file>
```

- Match each row to an account with `tier`, `role`, `billingState` and `usedFor`. Give each
  subagent the names of its accounts and `<accounts-file>`, never the passwords.
- Where possible, give each group different accounts. Then two groups do not change the same
  account at the same time. When two groups must share an account (often `pwtest`), tell both
  subagents so, and tell them not to change account settings, plan or team on it.
- Rows that change the plan or the team on `pwprofessional`, `pwmember` or `pwessential` change
  the state that later rows expect. Keep those rows in one subagent, in ID order. Today this
  means: give `group-team-management.json` and `group-billing-tiers.json` to the same subagent
  (session `rt-team-billing`), which runs the rows of both files together in ID order. Merge
  any other groups that change the same account in the same way.
- Earlier runs change the accounts. For example, `pwfree` ends as a paid plan after the upgrade,
  downgrade, cancel and renew rows, and `pwunpaid` or `pwended` can end with a paid plan after
  a checkout. Before Step 3, log in once with each account that a row needs and check that its
  tier, role and billing state match the file. If an account does not match, tell the user
  which accounts differ and ask whether to continue. If the user says to continue, the rows
  that need that account are `Not started`, with the note
  `Not run by Claude: <account> is <actual state>, expected <state in file>`.
- A subagent fills in the password with `jq`, so the password is not in the command. `fill`
  prints the code it ran, with the typed text, so throw its output away and print only whether
  it worked (a failed `fill` exits with 1):

  Before any fill, read the current page origin and require it to equal the origin of the
  configured staging URL. If the command, parsing or comparison fails, fail the row without
  filling the password. Shell-quote the configured URL when substituting it below:

  ```bash
  origin=$(npx -y @playwright/cli@0.1.22 -s=rt-<type> --raw eval 'location.origin' 2>/dev/null) || { echo "origin check failed"; exit 1; }
  node -e '
    try {
      const actual = JSON.parse(process.argv[1]);
      const url = new URL(process.argv[2]);
      if (typeof actual !== "string" || !["http:", "https:"].includes(url.protocol) || actual !== url.origin) process.exit(1);
    } catch { process.exit(1); }
  ' "$origin" '<config.staging_url>' || { echo "origin check failed"; exit 1; }
  ```

  ```bash
  npx -y @playwright/cli@0.1.22 -s=rt-<type> fill <ref> "$(jq -r '.<account>.password' <accounts-file>)" >/dev/null 2>&1 && echo filled || echo "fill failed"
  ```

  Never fill a password without `>/dev/null 2>&1`.

  The password is still an argument of the `npx`/node process while `fill` runs, so other users
  on the same machine can see it with `ps`. That is fine on your own laptop. Do not run the
  release test on a shared machine, such as the dev boxes.

- Never write a password into a note, a file, a screenshot name or the chat. In notes, name the
  account by its key (`pwfree`), not by its email.
- If no account in the file fits a row, the result for that row is `Not started`, with the
  reason in the note.

### Rules for each row

- Do the steps as written. Then compare what you see with `Expected result`.
- On the Insight Assistant, check the behaviour around an answer: tools, blocks, cards, sources
  and navigation. Do not judge whether the answer text is good. MLflow checks that.
- Payments: use only the Stripe test card `4242 4242 4242 4242`, with any future expiry date,
  any CVC and any name. Never use a real card.
- When a step creates something with a name (an interest, a collection, an agent), use a name
  with the date and the row ID. For example: `QA release 2026-10-14 TS-31`. Then other people
  can see where the data came from.
- Some rows need actions that a browser session cannot do. Do not pretend to do these actions.
  The result for such a row is `Not started` or `In progress` (see the status table), with the
  reason in the note. These actions are:
  - a Google or Microsoft login (OAuth popup)
  - reading an email inbox
  - waiting hours for a scheduled email
  - changing the database directly
- When a check fails, take a screenshot. Save it in the run folder as `<ID>-<short-name>.png`.

### Result for each row

Each subagent returns a JSON array with one object per row of its group, and no other text:

```json
[
  {
    "id": "TS-2",
    "status": "Done",
    "account": "pwmember",
    "note": "'Invalid email or password. Please try again.' is shown and the page stays on /auth/login",
    "screenshot": null
  }
]
```

Write each note as one line, with single quotes only. The Confluence connector cannot write a
line break in a cell.

Use these status values. People use the same values in the human guide.

| Status        | When                                                                                       |
| ------------- | ------------------------------------------------------------------------------------------ |
| `Done`        | You did every step and saw every part of the expected result.                              |
| `Failed`      | At least one part of the expected result did not occur, or an error occurred.              |
| `In progress` | You checked some parts and none of them failed. You could not check the other parts. The note names the parts that you could not check. |
| `Not started` | You could not check any part of the row. The note starts with `Not run by Claude:` and gives the reason. |

For `Failed`, the note tells what you did, what occurred, and what you expected. A developer
must be able to do the same steps and see the same problem.

## Step 4: Collect the results

Wait until all subagents return. Then:

1. Make one list with one result for each row in `release-test.csv`.
2. If a row has no result, give it `Not started` and the note
   `Not run by Claude: no result from the <type> group`.
3. Save the list as `results.json` in the run folder.

## Step 5: Write the results to the copy

Write all results in one edit, after all subagents return. Do not write a row while subagents
still run.

1. Load the edit format. Call `getContentFormatGuide` through `executeRead` with
   `toolName: "updateConfluenceDatabase"`. Then call it two more times, with the same
   `toolName` and each of these `reference` values:
   - `references/database/database-csv/references/update-format-reference.md`
   - `references/database/database-csv/references/values.md`

   The edit sets only the cells that you name. Use `""` for each cell that must not change.
   Then `Steps` and `Expected result` stay as they are.
2. Get the user's Atlassian account id from `atlassianUserInfo`. Put it in `Tested by`, in the
   format that `values.md` gives for a user field.
3. Upload each screenshot in `results.json` to the copy, one at a time:
   - Call `createConfluenceAttachment` through `executeWrite` with `cloudId`, `contentId` (the
     id of the copy), `localFilePath` (the absolute path of the screenshot) and `fileSize`.
   - Run the `uploadCommand` from the response right away with Bash. The token in it expires
     after 5 minutes. The command holds a token, so Claude Code asks the user to approve it.
     Do not print the token anywhere else.
   - From the JSON that the upload returns, keep `_links.base` + `downloadLink`. That is the
     link to the screenshot. `listConfluenceAttachments` does not list attachments on a
     database, so this link is the only way to find the file.
   - If an upload fails, keep the file name in the note and tell the user in the report.
4. Read the copy again as CSV immediately before the edit. `updateConfluenceContent` needs
   this current CSV in `body.context.content`.
5. For each row, set `Status`, `Tested by` and `Notes`. Write each Claude note in this format:
   `Claude <YYYY-MM-DD HH:MM> (<account>): <note>`. The time is the time of the edit, in
   Europe/Copenhagen time. If there is a screenshot, add ` Screenshot: <link>` at the end
   (the link from item 3).

   Some rows already have a note from the template, for example a known bug. Keep that note.
   Write it first, then ` | `, then the Claude note.
6. Send the edit with `updateConfluenceContent`. Use the id of the new copy and
   `body.format: "csv"`. Set `versionMessage` to
   `Claude release test results <YYYY-MM-DD HH:MM>`.

The connector has these known problems:

- End each CSV row with `\n` only. If a row ends with `\r\n`, the connector accepts the request
  but writes nothing.
- A cell cannot contain a line break. Write each note as one line.
- Use single quotes in cells. The connector escapes double quotes.
- A new version number does not show that the edit worked. Read the copy again. Check that each
  row has the status and the note that you sent.

Try the edit at most two times in total. If the second try fails, or if the check does not
match, tell the user which rows the connector did not write. `results.json` has all the results.

When the check is done, delete `<run-folder>/.playwright-cli/`. It holds the browser sessions,
which can contain login cookies and credentials. If you cannot delete it, warn the user in the
report.

## Report to the user

After you write and check the results, tell the user:

- the link to the copy
- the number of rows with each status
- a list of `Failed` rows: ID, task and one line about what occurred
- a list of rows that Claude could not run, grouped by reason
- the accounts whose plan, billing state, team or role this run changed, and what each one
  is now. Ask the user who resets them before the next run. Do not reset billing states
  yourself.
- the path of the run folder

The human guide says to make a Jira bug for each failed row. Do not make Jira bugs without the
user. Ask the user which failures need a bug.
