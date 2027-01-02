#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""The bookkeeping of /orchestrate, one call per step.

    orch.sh start (--branch feat/slug | --here | --pr N) [--base REF] [--spec FILE] [--intent FILE] [--new-task]
    orch.sh accept --scope PATH... [--run CMD]... [--red CMD TEXT]... [--new FILE...] [--pending PATH...] [--allow TEXT]... [-m MSG]...
    orch.sh context BASELINE [--add FILE]
    orch.sh mutate FILE.json --run CMD [--cwd DIR] [--link PATH...] [--jobs N]
    orch.sh guards BASELINE --run CMD [--cwd DIR] [--link PATH...] [--jobs N]
    orch.sh finish BASELINE [--base REF] [--allow TEXT]...
    orch.sh tests [--tests-at SHA | --pin SHA -- PATH... | --correct SHA --reason TEXT -- PATH... | --release --reason TEXT]

start makes or finds the worktree and the review context file. accept checks one subtask's changes and commits them.
context fills in the parts of the context file that git knows. mutate breaks the code in scratch copies and reports
which tests notice. guards does that for each guard and filter that the range adds in Python files. finish checks the branch against the base, the open PRs and the CI workflows.
tests records the acceptance tests that must stay as they are, checks them, and ends that with --release when the user
approves. start, accept and finish check them too;
accept and finish take --tests-at SHA, the pin they must find. A changed or unverifiable test means: stop and ask.
Nothing here pushes, or writes to GitHub. Exit 1: something must be fixed. Exit 2: bad arguments.
Exit 3: the PR is someone else's. Exit 4: the session is too large to start in.
"""
import argparse
import ast
import concurrent.futures
import contextlib
import io
import itertools
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tokenize
import tomllib
from pathlib import Path

MAX_WORKFLOW = 8000  # characters
BIG_SESSION = 100_000  # tokens; every later turn reads them again
SPEC_PARTS = ('Goals', 'Non-goals', 'Constraints', 'Acceptance criteria', 'Test seams', 'Defaults')
PIN_HEAD = 'Protected tests'
BY_HAND = ('Callers', 'Wrapping control flow', 'Sibling files', 'Dependency source', 'Env vars and config keys', 'PR discussion')
LOCKS = re.compile(r'(^|/)(uv\.lock|poetry\.lock|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|bun\.lockb?|deno\.lock|composer\.lock|Gemfile\.lock|Pipfile\.lock|pdm\.lock|Cargo\.lock|go\.sum)$')
MANIFEST = re.compile(r'(^|/)(pyproject\.toml|package\.json|requirements[\w.-]*\.txt|Cargo\.toml|go\.mod|composer\.json|Gemfile|Pipfile)$')
DEPLOY = re.compile(r'(^|/)(\.github/workflows/|k8s/|deploy/|charts?/|[\w.-]*Dockerfile|[\w.-]*compose[\w.-]*\.ya?ml|\.env\.[\w.-]*(example|sample))')
# Short on purpose, and SKILL.md gives both lists in full: what they don't have is for whoever reads the diff.
TEST = re.compile(r'(^|/)((tests?|__tests__|__snapshots__)/.+|test_[^/]*|[^/]*(_test|\.test|_spec|\.spec)\.[^/]+|conftest\.py)$')
SKIP = re.compile(r'skip|xfail|\.only\b|@disabled|#\[ignore', re.IGNORECASE)
LEFTOVER = re.compile(r'\[?DEBUG-[0-9a-fA-F]{4}\b|\bponytail:')
CONFLICT = re.compile(r'^(<{7}|>{7}) ')


def run(*cmd, cwd=None):
    try:
        r = subprocess.run(cmd, capture_output=True, check=False, cwd=cwd, env=command_env())
        # not text=True: it makes a line break of a lone carriage return, and the rest of that line would lose its + or -
        return subprocess.CompletedProcess(cmd, r.returncode, *(x.decode(errors='replace') for x in (r.stdout, r.stderr)))
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, '', f'{cmd[0]} is not installed')


def git(*args, cwd=None):
    r = run('git', '-c', 'core.quotePath=false', '-c', 'log.showSignature=false', *args, cwd=cwd)
    if r.returncode:
        sys.exit(f"git {' '.join(args[:4])} failed: {r.stderr.strip()[:600]}")
    return r.stdout.strip('\n')


def git_diff(*args, moves='-M'):
    """A diff in the format diff_lines reads, whatever the user's git settings are."""
    return git('-c', 'diff.relative=false', 'diff', '--no-color', '--no-ext-diff', '--no-textconv', moves, '--src-prefix=a/', '--dst-prefix=b/', *args)


def names(span):
    """The changed files, with both sides of a rename."""
    return [f for f in git('-c', 'diff.relative=false', 'diff', '--no-renames', '--name-only', '-z', span).split('\0') if f]


def literal(paths):
    """Git reads app/[id] as a pattern unless told not to."""
    return [f':(literal){p}' for p in paths]


def read(path):
    try:
        return Path(path).read_text()
    except (OSError, UnicodeDecodeError) as e:
        sys.exit(f'cannot read {path}: {e}')


def try_git(*args):
    r = run('git', *args)
    return r.stdout.strip() if r.returncode == 0 else ''


def gh_json(*args):
    """The parsed reply, or None after saying what was not read: silence would look like 'nothing found'."""
    r = run('gh', *args)
    if r.returncode:
        print(f"NOT CHECKED: gh {' '.join(args[:3])}: {r.stderr.strip()[:200]}")
        return None
    return json.loads(r.stdout)


def gh_login():
    r = run('gh', 'api', 'user', '-q', '.login')
    return r.stdout.strip() if r.returncode == 0 else ''  # it prints an error to stdout


def author(pr):
    return (pr.get('author') or {}).get('login') or 'unknown'


def exists(ref):
    return bool(try_git('rev-parse', '-q', '--verify', ref + '^{commit}'))


def trunks():
    """The shared branches of the repo, the one that work starts from first."""
    refs = ['origin/development', try_git('symbolic-ref', '--short', 'refs/remotes/origin/HEAD'), 'origin/main', 'origin/master']
    return [r for r in dict.fromkeys(refs) if r and exists(r)]


def pick_base(name):
    found = [r for r in (f'origin/{name}', name) if exists(r)] if name else trunks()
    return found[0] if found else sys.exit(f"no such base: {name or 'origin has no development, main or master'}")


def tracks_specs(ref='HEAD'):
    return bool(try_git('ls-tree', ref, 'specs/'))


def changed(cwd=None):
    """[(status, path)] of uncommitted files, both sides of a rename."""
    rows = git('status', '--porcelain', '-z', '--no-renames', '--untracked-files=all', cwd=cwd).split('\0')
    root = Path(git('rev-parse', '--show-toplevel', cwd=cwd))
    trees = [f'worktree {root / r[3:-1]}' for r in rows if r.endswith('/')]  # the worktree of another task can be in this one
    trees = {x for x in trees if x in git('worktree', 'list', '--porcelain').split('\n')} if trees else ()
    return [(r[:2], r[3:]) for r in rows if r and f'worktree {root / r[3:-1]}' not in trees]


def is_new_spec(s, p):
    """A spec that /plan-task wrote: it stays out of the commits, and in nobody's way."""
    return p.startswith('specs/') and (s == '??' or 'A' in s)


def context_file(branch):
    common = git('rev-parse', '--path-format=absolute', '--git-common-dir')
    return Path(common) / 'review-context' / f"{branch.replace('/', '-')}.md"


def fences(text, old=False):
    """(line, whether a code fence is open after it, the marker when it opens one that never closes). A bare marker closes a fence.
    With old, for a context file that is already there: hand-written ones have closing markers glued to a line of text. Such a one
    counts behind the last line of git diff --stat, or when the next bare marker is below a heading and all fences after it still pair up."""
    lines = text.splitlines()
    heading, end, paired = len(lines), {}, [True] * (len(lines) + 1)  # paired[i]: every fence from line i on is closed
    for i in range(len(lines) - 1, -1, -1):
        paired[i] = paired[i + 1]
        if mark := re.match(r'\s*(?:(?:[-*+]|\d+[.)])\s+)*(`{3,}(?=[^`]*$)|~{3,})', lines[i]):
            closer = re.compile((r'(\d+ files? changed, .*\))?' if old else '') + rf'{mark[1]}{mark[1][0]}*')
            bare = next((n for n in range(i + 1, len(lines)) if closer.fullmatch(lines[n].strip())), None)
            if old and (bare is None or bare > heading):
                glued = next((n for n in range(i + 1, heading) if lines[n].rstrip().endswith(mark[1])), None)
                if glued is not None and paired[glued + 1]:
                    bare = glued
            end[i] = (bare, mark[1])
            paired[i] = bare is not None and paired[bare + 1]
        if lines[i].startswith('## '):
            heading = i
    until = -1
    for i, line in enumerate(lines):
        last, marker = end.get(i, (i, '')) if i > until else (until, '')
        until = max(until, i if last is None else last)
        yield line, i < until, marker if last is None else ''


def sections(text):
    """{heading: body} of the ## sections, ignoring # lines inside code fences. Text above the first one is under ''.
    A fence that is never closed is plain text: it must not hide the sections below it."""
    return by_heading(fences(text))


def by_heading(rows):
    found, name = {'': []}, ''
    for line, inside_fence, _ in rows:
        if not inside_fence and line.startswith('## '):
            name = line[3:].strip()
            found.setdefault(name, [])
        else:
            found[name].append(line)
    return {k: '\n'.join(v).strip() for k, v in found.items() if k or ''.join(v).strip()}


def closed(text):
    """The text with its open code fence closed, so that it can't swallow the next section."""
    fence = next((mark for *_, mark in fences(text) if mark), '')
    return f'{text}\n{fence}' if fence else text


def is_record_heading(line):
    return line.startswith('## ') and line[3:].strip() == PIN_HEAD


def quoted(text):
    """The text without a line that a reader takes for a heading of the context file."""
    return '\n'.join('\\' + x if x.startswith('## ') else x for x in text.splitlines())


def split_record(ctx):
    """(number of record headings, the record lines, the rest of the context file). Code fences don't count here: one must never hide a pin."""
    count, mine, record, rest = 0, False, [], []
    for line in ctx.read_text().splitlines() if ctx.exists() else []:
        if line.startswith('## '):
            mine = is_record_heading(line)
            if mine:
                count += 1
                continue
        (record if mine else rest).append(line)
    return count, [x for x in record if x.strip()], '\n'.join(rest)


def record_section(lines):
    return f'\n## {PIN_HEAD}\n\n' + ''.join(f'{x}\n' for x in lines)


def whole_intent(text, generated=False):
    """The sections of text. A PR body in Intent can have ## headings of its own: make them ###. Intent ends at the first
    section that is written by hand, or in the context file itself at the last Range, which the script writes."""
    lines = list(fences(text, old=generated))
    heads = [(i, x[3:].strip()) for i, (x, fence, _) in enumerate(lines) if not fence and x.startswith('## ')]
    begin = next((i for i, name in heads if name == 'Intent'), len(lines))
    after = [(i, name) for i, name in heads if i > begin]
    last = next((i for i, name in reversed(after) if generated and name == 'Range'), len(lines))
    end = next((i for i, name in after if name in (*BY_HAND, PIN_HEAD) and i < last), last)
    inner = {i for i, _ in after if i < end}
    return by_heading(('#' * (i in inner) + x, *row) for i, (x, *row) in enumerate(lines))


def set_aside(ctx):
    """An earlier task's context file is not that of the new one. It is moved, not removed."""
    if ctx.exists():
        old = next(p for n in itertools.count(1) if not (p := ctx.with_name(f"{ctx.name}.old{n if n > 1 else ''}")).exists())
        ctx.replace(old)
        print(f'The context file of an earlier task is now {old}')


def merge_context(ctx, new, add=None, only_intent=False, spec=''):
    """Put new sections in the context file. Those of the file add replace the old ones, but its Intent and the text above
    its first heading are added to the old Intent. With only_intent, a file without an Intent section is all Intent.
    spec goes into Intent too, in the place of an earlier text with the same first and last line."""
    count, record, rest = split_record(ctx)
    if count > 1 or count and not record or any(not x.startswith('{') for x in record):
        sys.exit(f'{ctx}: "## {PIN_HEAD}" stands there more than once, or without a record, or above other text. Not rewritten: '
                 'ask the user to take the quoted heading out')
    old = whole_intent(rest, generated=True)
    more = whole_intent(read(add)) if add else {}
    if more.pop(PIN_HEAD, None) is not None:
        print(f'WARNING: the "## {PIN_HEAD}" section of {add} is ignored')
    spec = quoted(spec)
    old, new, more = ({k: quoted(v) for k, v in x.items()} for x in (old, new, more))
    if only_intent and 'Intent' not in more:
        more = {'Intent': '\n\n'.join(f'### {k}\n\n{closed(v)}' if k else closed(v) for k, v in more.items())}
    if ignored := [k for k in more if k in new or k == 'Baselines']:
        print(f'Ignored in {add}, as this script fills them in: {", ".join(ignored)}')
        more = {k: v for k, v in more.items() if k not in ignored}
    top = old.pop('', '')
    intent = old.pop('Intent', '')
    if spec:
        lines = spec.split('\n')
        block = re.compile(rf'^{re.escape(lines[0])}\n(?:(?!{re.escape(lines[0])}$).*\n)*?{re.escape(lines[-1])}$', re.MULTILINE)
        intent = block.sub(lambda m: spec, intent) if block.search(intent) else f'{closed(intent)}\n\n{spec}'
    for x in (more.pop('', ''), more.pop('Intent', '')):
        if x and f'\n\n{closed(x)}\n\n' not in f'\n\n{intent}\n\n':
            intent = f'{closed(intent)}\n\n{closed(x)}'
    intent = intent.strip().removeprefix('none given').strip()
    # Baselines come first: every heading after Intent can belong to it.
    body = {k: v for k, v in {**old, **more, **new}.items() if k == 'Baselines'} | {'Intent': intent or 'none given'} | new | {**old, **more, **new}
    ctx.parent.mkdir(exist_ok=True)
    ctx.write_text('\n\n'.join([*([closed(top)] if top else []), *(f'## {k}\n\n{closed(v)}' for k, v in body.items())]) + '\n'
                   + (record_section(record) if count else ''))


class Blocked(Exception):
    pass


class OtherBranch(Blocked):
    pass


def load_pins():
    branch = git('branch', '--show-current')
    if not branch:
        raise Blocked('detached HEAD')
    ctx = context_file(branch)
    try:
        count, lines, _ = split_record(ctx)
    except (OSError, UnicodeError) as e:
        raise Blocked(f'cannot read {ctx}: {e}') from e
    if count > 1 or count and not lines:
        raise Blocked(f'{ctx}: several "## {PIN_HEAD}" headings, or an empty one')

    def strings(x):
        return isinstance(x, list) and all(isinstance(s, str) for s in x)

    pin = None
    for line in lines:
        try:
            r = json.loads(line)
            ok = (isinstance(r['branch'], str) and re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', r['commit']) and strings(r['paths'])
                  and (pin and r['reason'].strip() and strings(r['removed']) if 'reason' in r or 'removed' in r
                       else not pin and r['paths']))
        except (ValueError, KeyError, TypeError, AttributeError):
            ok = False
        if not ok:
            raise Blocked(f'{ctx}: malformed record')
        if r['branch'] != branch:
            raise OtherBranch(f"{ctx}: a record of branch {r['branch']}, not {branch}")
        pin = r if r['paths'] else None
    return branch, ctx, pin


def comparisons(sha):
    return {'HEAD': [sha, 'HEAD'], 'index': ['--cached', sha], 'worktree': []}


def drifted(*args):
    r = run('git', '--literal-pathspecs', 'diff', '--no-renames', '--name-only', '-z', '--exit-code', *args)
    found = list(dict.fromkeys(p for p in r.stdout.split('\0') if p))
    if r.returncode != bool(found):
        raise Blocked(f'git diff exit {r.returncode}: {r.stderr.strip()[:200]}')
    return found


def compare(sha, paths):
    flags_of = run('git', '--literal-pathspecs', 'ls-files', '-v', '-z', '--', *paths).stdout.split('\0')
    if hidden := [x[2:] for x in flags_of if x and (x[0] == 'S' or x[0].islower())]:
        raise Blocked(f"skip-worktree or assume-unchanged keeps git from comparing {', '.join(hidden)}")
    found = {}
    for where, args in comparisons(sha).items():
        for p in drifted(*args, '--', *paths):
            found.setdefault(p, []).append(where)
    return found


def guard(tests_at, show=False):
    pin = None
    try:
        pin = load_pins()[2]
        if tests_at is not None and (not pin or tests_at != pin['commit']):
            raise Blocked(f'--tests-at {tests_at!r} is not the recorded commit')
        found = compare(pin['commit'], pin['paths']) if pin else {}
    except Blocked as e:
        known = f" (pin {pin['commit']}: {', '.join(pin['paths'])})" if pin else ''
        print(f'PROTECTED TESTS NOT VERIFIED: {e}{known}')
    else:
        if not found:
            if show:
                print(f"Protected tests unchanged since {pin['commit']}: {', '.join(pin['paths'])}" if pin else 'No protected tests.')
            return 0
        print(f"PROTECTED TESTS CHANGED since {pin['commit']}")
        for path, where in found.items():
            print(f"- {path} ({', '.join(where)})")
        print('See the difference with:')
        for where, args in comparisons(pin['commit']).items():
            if paths := [p for p in found if where in found[p]]:
                print('  ' + shlex.join(['git', '-C', os.getcwd(), '--literal-pathspecs', 'diff', *args, '--', *paths]))
    print('Stop and ask the user. Nothing was restored.')
    return 1


def append_record(ctx, new):
    _, lines, rest = split_record(ctx)
    ctx.parent.mkdir(exist_ok=True)
    ctx.write_text(rest.rstrip() + '\n' + record_section([*lines, json.dumps(new)]))


def release(reason):
    branch, ctx, old = load_pins()
    if not old:
        raise Blocked('there is no pin to release')
    if not (reason or '').strip():
        raise Blocked('--release needs a --reason')
    head = git('rev-parse', 'HEAD')
    try:
        found = compare(old['commit'], old['paths'])
        state = 'CHANGED since that pin: ' + ', '.join(f"{p} ({', '.join(w)})" for p, w in found.items()) if found else 'No released file differs from that pin.'
    except Blocked as e:
        state = f'NOT COMPARED with that pin: {e}'
    append_record(ctx, {'branch': branch, 'commit': head, 'paths': [], 'reason': reason, 'removed': old['paths']})
    print(f"Released {old['commit']}: {', '.join(old['paths'])}\n{state}\nNothing is protected now.")


def record(sha, a):
    branch, ctx, old = load_pins()
    paths = list(dict.fromkeys(a.paths))
    if sha != git('rev-parse', 'HEAD'):
        raise Blocked(f'{sha!r} is not the full SHA of HEAD')
    if a.pin is not None and old:
        raise Blocked('there is a pin already: use --correct, or --release to end it')
    if a.pin is None and not old:
        raise Blocked('there is no pin to correct')
    if a.pin is None and not (a.reason or '').strip():
        raise Blocked('--correct needs a --reason')
    if not paths:
        raise Blocked('no paths')
    tree = {x.split('\t', 1)[1]: x[:6] for x in git('ls-tree', '-r', '-z', '--full-tree', sha).split('\0') if x}
    if bad := [p for p in paths if tree.get(p) not in ('100644', '100755')]:
        raise Blocked(f"not a regular file of the commit: {', '.join(bad)}")
    if dirty := compare(sha, paths):
        raise Blocked(f"uncommitted changes: {', '.join(dirty)}")
    new = {'branch': branch, 'commit': sha, 'paths': paths}
    if old:
        if moved := drifted(old['commit'], 'HEAD^', '--', *old['paths']):
            raise Blocked(f"HEAD^ already differs from the pin: {', '.join(moved)}")
        touched = drifted('HEAD^', 'HEAD')
        if other := [p for p in touched if p not in {*old['paths'], *paths}]:
            raise Blocked(f"the commit also touches unprotected files: {', '.join(other)}")
        if not touched:
            raise Blocked('the commit touches no protected file')
        removed = [p for p in old['paths'] if p not in paths]
        if kept := [p for p in removed if p in tree]:
            raise Blocked(f"still in the commit, so it must stay listed: {', '.join(kept)}")
        new |= {'reason': a.reason, 'removed': removed}
    append_record(ctx, new)
    print(f"Recorded {sha}: {', '.join(paths)}")
    if old:
        print(f"Previous: {old['commit']}\nChanged: {', '.join(touched)}\nRemoved: {', '.join(removed) or 'none'}\n"
              'The new expectation is not verified yet: verify it on its own, then rerun acceptance and the final checks.')


def tests(a):
    os.chdir(git('rev-parse', '--show-toplevel'))
    sha = a.pin if a.pin is not None else a.correct
    if sha is None and not a.release:
        return guard(a.tests_at, show=True)
    try:
        release(a.reason) if a.release else record(sha, a)
    except Blocked as e:
        print(f'NOT RECORDED: {e}')
        return 1
    return 0


def session_tokens():
    """Context size of the calling Claude Code session at its last turn, or 0 when unknown."""
    sid, size = os.environ.get('CLAUDE_CODE_SESSION_ID'), 0
    root = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects'
    for f in root.glob(f'*/{sid}.jsonl') if sid else ():
        with f.open(errors='replace') as rows:
            for line in rows:
                if '"usage"' not in line or '"assistant"' not in line:
                    continue
                try:
                    u = (json.loads(line).get('message') or {}).get('usage') or {}
                except (ValueError, AttributeError):
                    continue
                size = sum(u.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')) or size
    return size


def not_yours(what, names, base=''):
    print(f'STOP: {what}\nBuilding it would run code of others here: use /review-pr.\n'
          'Only if the user says that this code is safe, add: ' + ' '.join(f'--trust {shlex.quote(n)}' for n in names)
          + (f'\nOnly if the user says that this work starts from another shared branch, add: --base {base}' if base else ''))
    return 3


def strangers(refs, known, trusted):
    """{email: a commit} of the commits in refs that are in none of the refs in known, and by neither you nor someone trusted.
    An email in a commit can be forged: this finds the code of colleagues, it does not stop an attacker."""
    me = gh_login().lower()
    fine = {git('config', '--default', '', 'user.email').lower(), me, *trusted} - {''}
    found = {}
    for line in git('log', '--format=%ae%x09%h %s', *refs, '--not', *known, '--').split('\n'):
        if not line:
            continue
        email, commit = line.split('\t', 1)
        email = email or 'unknown'
        web = re.fullmatch(r'(?:\d+\+)?(.+)@users\.noreply\.github\.com', email.lower())
        if email.lower() not in fine and not (web and web[1] in fine):
            if web and not me:
                sys.exit(f'could not read your GitHub login, so nothing was started: {email} can be you')
            found.setdefault(email, commit)
    return found


def pr_of_branch():
    """gh knows the PR of a branch that it checked out."""
    r = run('gh', 'pr', 'view', '--json', 'number,author,state,baseRefName')
    if r.returncode == 0:
        return json.loads(r.stdout)
    if any(x in r.stderr for x in ('no pull requests found', 'known GitHub host', 'no git remotes found')):
        return None
    sys.exit(f'could not check whose PR this branch is, so nothing was started: {r.stderr.strip()[:300]}')


def start(a):
    spec = Path(a.spec).resolve() if a.spec else None
    text = read(spec) if spec else ''
    if a.intent:
        a.intent = str(Path(a.intent).resolve())
        read(a.intent)
    size = session_tokens()
    if spec and size > BIG_SESSION and not a.keep_session:
        print(f'STOP: this session holds {size // 1000}k tokens, and every turn of the build reads them again. The spec has what '
              f'the build needs.\nAsk whether to run /clear and start again with {spec}, or to go on here (--keep-session).')
        return 4
    fetched = run('git', 'fetch', '-q', 'origin')
    here = Path(git('rev-parse', '--show-toplevel'))
    pr, branch, base_name, trusted = None, a.branch, a.base, [x.lower() for x in a.trust]
    if a.pr:
        pr = gh_json('pr', 'view', a.pr, '--json', 'number,author,headRefName,baseRefName,isCrossRepository')
        me = gh_login()
        if not pr or not me:
            sys.exit('could not read the PR and its author, so nothing was started')
        if author(pr) != me and author(pr).lower() not in trusted:
            return not_yours(f"PR #{pr['number']} is by {author(pr)}", [author(pr)])
        if pr['isCrossRepository']:
            sys.exit(f"the branch of PR #{pr['number']} by {author(pr)} is on a fork: run gh pr checkout {pr['number']}, then start --here"
                     + ''.join(f' --trust {shlex.quote(x)}' for x in a.trust))
        branch, base_name = pr['headRefName'], base_name or pr['baseRefName']
    base = pick_base(base_name)
    if a.here:
        branch = try_git('branch', '--show-current')
        if not branch or branch in ('main', 'master', 'development', *(x.removeprefix('origin/') for x in (base, *trunks()))):
            sys.exit(f"--here needs a feature branch, not {branch or 'a detached HEAD'}: pass --branch")
        pr = pr_of_branch()
        if pr and pr['state'] != 'MERGED' and author(pr).lower() not in trusted:
            me = gh_login() or sys.exit('could not read your GitHub login, so nothing was started')
            if author(pr) != me:
                return not_yours(f"PR #{pr['number']} of this branch is by {author(pr)}", [author(pr)])
        if pr and pr['state'] == 'OPEN' and not a.base and exists(f"origin/{pr['baseRefName']}"):
            base = f"origin/{pr['baseRefName']}"
        refs = ['HEAD']
    else:
        refs = [x for x in (f'origin/{branch}', f'refs/heads/{branch}') if exists(x)] if a.pr else [base]
        if not refs:
            sys.exit(f'origin has no branch {branch}, so nothing was started')
    # Before anything is checked out or merged: git hooks can be in the repo. A base that the user named is their choice,
    # but one that a PR names can be a colleague's branch.
    known = [*(trunks() or [base]), *([base] if a.base else [])]
    if theirs := strangers(refs, known, trusted):
        return not_yours(f'{branch} holds unmerged commits by others:\n' + '\n'.join(f'  {who}: {commit}' for who, commit in theirs.items()), theirs,
                         '' if a.base else shlex.quote(pr['baseRefName']) if pr and f"origin/{pr['baseRefName']}" not in known else 'BRANCH')
    ctx = context_file(branch)
    if twin := next((x for x in git('for-each-ref', '--format=%(refname:lstrip=2)', 'refs/heads').split('\n') if x != branch and context_file(x) == ctx), None):
        sys.exit(f'the branches {twin} and {branch} would share the context file {ctx}, so nothing was started: '
                 + ('pick another name' if a.branch else 'rename one of them, or delete it if it is no longer needed'))
    if a.here:
        tree = here
    else:
        trees = dict(re.findall(r'^worktree (.+)\n(?:HEAD .+\n)?branch refs/heads/(.+)$', git('worktree', 'list', '--porcelain'), re.MULTILINE))
        tree = next((Path(p) for p, b in trees.items() if b == branch), None)
        if tree and not tree.is_dir():
            sys.exit(f'the worktree {tree} of branch {branch} is gone: run git worktree prune, then '
                     + ('start again' if a.pr else f'pick another name, or git switch {branch} and start --here'))
        if tree and not a.pr:
            sys.exit(f'branch {branch} is already checked out in {tree}: pick another name, or run this there with --here')
        if not tree:
            main = Path(git('worktree', 'list', '--porcelain').split('\n')[0].removeprefix('worktree '))
            tree = main / branch
            if tree.exists():
                sys.exit(f'{tree} exists already and is not the worktree of {branch}, so nothing was started' + ('' if a.pr else ': pick another name'))
            if not a.pr:
                if exists(f'refs/heads/{branch}'):
                    sys.exit(f'there is a branch {branch} already: pick another name, or git switch {branch} and start --here')
                if exists(f'origin/{branch}'):
                    sys.exit(f'origin has a branch {branch} already: pick another name, or git switch {branch} and start --here (git fetch -p, if it is gone there)')
                what = ['--no-track', '-b', branch, str(tree), base]
            elif exists(f'refs/heads/{branch}'):
                what = [str(tree), branch]
            else:  # by its full name: with only the branch, git can take it from another remote
                what = ['-b', branch, str(tree), f'origin/{branch}']
            if (r := run('git', 'worktree', 'add', '-q', *what)).returncode:
                why = (r.stderr or r.stdout).strip() or f'exit {r.returncode}'
                if not tree.is_dir():
                    sys.exit(f'git worktree add failed: {why}')
                print(f'WARNING: the worktree is made, but a git hook failed: {why}')
    if dirty := [(s, p) for s, p in changed(tree) if not is_new_spec(s, p)]:
        listed = '\n'.join(f'  {s} {p}' for s, p in dirty[:20])
        if not a.branch:
            print(f'STOP: uncommitted changes in {tree}. Ask how to handle them:\n{listed}')
            return 1
        print(f'WARNING: a git hook or filter changed files in the new worktree:\n{listed}')
    if a.pr and try_git('rev-parse', '-q', '--verify', f'origin/{branch}') and (r := run('git', 'merge', '-q', '--ff-only', f'origin/{branch}', cwd=tree)).returncode:
        sys.exit(f'{tree} and origin/{branch} have different commits, and this run stops here. Merge or rebase in that worktree, then start again: {r.stderr.strip()[:300]}')
    head = git('rev-parse', 'HEAD', cwd=tree)
    print(f'Worktree: {tree}\nBranch: {branch}\nBaseline: {head}')
    print(f"Base: {base}, {git('rev-list', '--count', f'{head}..{base}')} commits ahead of the baseline"
          + (' (FETCH FAILED, may be old)' if fetched.returncode else '') + ('' if base in trunks()[:1] else f'. Pass --base {shlex.quote(base)} to finish'))
    os.chdir(tree)
    if a.new_task or a.branch:
        try:
            load_pins()
        except OtherBranch:  # it is gone: start stops above when two branches share this file
            set_aside(ctx)
        except Blocked:
            pass  # guard tells
    if ctx.exists() and guard(None, show=True):
        print(f'Context file: {ctx}')
        return 1
    parts = sections(text)
    block = ''
    if spec:
        body = [f'### {k}\n\n{closed(parts[k])}' for k in SPEC_PARTS if parts.get(k)]
        block = '\n\n'.join([f'<!-- spec: {spec} -->\n\nSpec: {spec}', *body, f'<!-- end of spec: {spec} -->'])
    if a.new_task or a.branch:
        if load_pins()[2]:
            print(f'STOP: the pin above is still active, and a new task moves its record away. Ask the user whether to release it.\nContext file: {ctx}')
            return 1
        set_aside(ctx)
    existed = ctx.exists()
    # Not worked out here which one counts: after a rebase, a merge or a push to the base only the reader can tell.
    starts = whole_intent(ctx.read_text(), generated=True).get('Baselines', '').split() if existed else []
    own = git('log', '--no-merges', '--format=  %h %s', f'{base}..HEAD', cwd=tree)
    if own or [x for x in starts if x != head]:
        print(''.join(f'{x}\n' for x in ['Earlier runs on this branch started at:', *(f'  {x}' for x in starts)] if starts)
              + f'Commits of the branch that are not in {base}, newest first:\n{own or "  none"}\n'
              'Which baseline to use:\n  a new task, or a new round on a PR: HEAD, as above\n  a task you go on with: '
              + (f"{try_git('merge-base', base, head)} if all these commits are of that task, which leaves out what came from {base}. Else " if own else '')
              + 'the commit before its first one, which can be in the base already'
              + ('\nIf the context file is about another task, run this again with --here --new-task in the worktree' if existed else ''))
    merge_context(ctx, {'Baselines': '\n'.join(dict.fromkeys([*starts, head]))}, a.intent, only_intent=True, spec=block)
    print(f"Context file: {ctx} ({'existed: read it' if existed else 'new'}{', spec sections copied' if spec else ''}{', your intent added' if a.intent else ''})")
    if spec and not parts.get('Acceptance criteria'):
        print('WARNING: the spec has no "Acceptance criteria" section')
    return 0


def repo_path(p):
    """A scope entry as git names it, seen from the repo root."""
    p = Path(p)
    return os.path.relpath(p.parent.resolve() / p.name if p.is_absolute() else p)


def inside(path, scope):
    return any(s == '.' or path == s or path.startswith(s + '/') or glob_match(path, [s], stars_only=True) for s in scope)


def diff_lines(text):
    """(path, '+' or '-', line) for each changed line of a unified diff."""
    old = new = None
    hunk = False
    for line in text.split('\n'):
        if line.startswith('diff --git '):
            hunk = False
        elif line.startswith('@@'):
            hunk = True
        elif not hunk and line.startswith('--- '):
            old = line[4:].rstrip('\t').removeprefix('a/')
        elif not hunk and line.startswith('+++ '):
            new = line[4:].rstrip('\t').removeprefix('b/')
        elif hunk and line[:1] in ('+', '-'):
            yield (new if line[0] == '+' or new != '/dev/null' else old), line[0], line[1:]


def flags(*span, allow=()):
    """Lines that make a test weaker, or that must not be committed. allow: texts of skips and leftovers that are meant to be there."""
    found = []

    def show(line):
        return ''.join(c if c.isprintable() or c == '\t' else '?' for c in line.strip()[:140])

    def lines(moves):
        # --text: git shows no lines of a file that it takes for binary. The other one: a line that only gains or loses its line end is the same.
        return diff_lines(git_diff('--text', '--ignore-cr-at-eol', *span, moves=moves))
    for p, s, x in lines('-M'):
        x = x.replace('\0', '')  # UTF-16 has one in each letter
        kind = 'test skipped' if TEST.search(p) and SKIP.search(x) else 'leftover' if CONFLICT.search(x) or (not p.endswith('.md') and LEFTOVER.search(x)) else ''
        if s == '+' and kind and not any(t.strip() and t.strip() in x for t in allow):
            found.append(f'{kind}: {p}: {show(x)}')
    # An existing test may only grow. Without moves: a file with another name can be one that the test runner does not find.
    gone = {}
    for p, s, x in lines('--no-renames'):
        if s == '-' and TEST.search(p) and x.strip():
            gone.setdefault(p, []).append(show(x))
    for p, old in gone.items():
        found += [f'test changed: {p}: {x}' for x in old[:3]] + ([f'test changed: {p}: and {len(old) - 3} more lines'] if len(old) > 3 else [])
    return found


LIVE = set()  # process groups of the commands that run now
COPIES = set()  # the scratch folder of mutate
STOPPED = []
STARTING = threading.Lock()  # held until a new command is in LIVE


class Output(io.TextIOBase):
    """stdout that writes each text at once, so that a killed run keeps it, and that carries on when its reader is gone."""
    def __init__(self, out):
        self.out = out

    def write(self, text):
        with contextlib.suppress(BrokenPipeError):
            self.out.write(text)
            self.out.flush()
        return len(text)


def on_signals(do):
    """Call do with the first signal, in a thread of its own: Python runs a handler in the main thread, and only when that is not waiting for a lock."""
    out, into = os.pipe()
    os.set_blocking(into, False)
    signal.set_wakeup_fd(into)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, lambda *_: None)
    threading.Thread(target=lambda: do(os.read(out, 1)[0]), daemon=True).start()


def stop(signum):
    """The commands have their own process groups, so a signal to this script does not reach them."""
    with STARTING:
        STOPPED.append(signum)
        for group in list(LIVE):
            kill(group)
    for _ in range(50):  # what was killed can still be writing
        for copy in list(COPIES):
            shutil.rmtree(copy, ignore_errors=True)
        if not any(map(os.path.exists, list(COPIES))):
            break
        time.sleep(0.02)
    os._exit(128 + signum)  # sys.exit would only end this thread


def park():
    """After a signal nothing goes on: stop() ends the program."""
    while STOPPED:
        time.sleep(1)


def kill(group):
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signal.SIGKILL)


def command_env():
    """The environment of the caller. uv run --script puts its own Python in PATH and VIRTUAL_ENV, so take them from uv itself, our parent."""
    env = dict(os.environ)
    if Path(sys.prefix).name.startswith('orch-'):
        env.pop('VIRTUAL_ENV', None)
        env['PATH'] = os.pathsep.join(x for x in env['PATH'].split(os.pathsep) if x != os.path.join(sys.prefix, 'bin'))
        with contextlib.suppress(OSError):  # only Linux has /proc, elsewhere VIRTUAL_ENV stays unset
            old = Path(f'/proc/{os.getppid()}/environ').read_bytes().split(b'\0')
            env |= dict(os.fsdecode(x).split('=', 1) for x in old if x.startswith(b'VIRTUAL_ENV='))
    return env | {'PYTHONDONTWRITEBYTECODE': '1'}


def shell(cmd, cwd=None, timeout=1800, env=None):
    """(exit code or None on a timeout, output)"""
    with tempfile.TemporaryFile('w+', errors='replace') as out:  # a file: a pipe would wait for what the command left running
        with STARTING:
            park()
            p = subprocess.Popen(['bash', '-o', 'pipefail', '-c', cmd], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 cwd=cwd, env=env or command_env(), start_new_session=True)
            LIVE.add(p.pid)
        try:
            rc = p.wait(timeout)
        except subprocess.TimeoutExpired:
            return None, f'timed out after {timeout} s'
        finally:
            kill(p.pid)  # what the command started must not outlive it
            p.wait()
            LIVE.discard(p.pid)
        park()
        out.seek(0)
        return rc, out.read().strip()


def verdict(rc, out, red=None):
    """What is wrong with the result of a command, or ''. red: the text with which it must fail."""
    if rc is None:
        return 'timed out'
    if rc == 141:
        return 'closed its pipe early (use tail, not head or grep -q)'
    if rc in (126, 127) or (rc and 'error: Failed to spawn' in out):
        return 'could not run'
    if red is None:
        return 'fails' if rc else ''
    if not rc:
        return 'should fail but passes'
    return '' if red.strip() and red in out else f'fails, but its output does not have {red!r}'


def accept(a):
    os.chdir(git('rev-parse', '--show-toplevel'))
    if guard(a.tests_at):
        return 1
    if a.message and any(try_git('rev-parse', '-q', '--verify', x) for x in ('MERGE_HEAD', 'CHERRY_PICK_HEAD')):
        sys.exit('a merge or cherry-pick is in progress, and git commits only all of it: check it, then run git commit --no-edit')
    scope, pending = [repo_path(s) for s in a.scope], [repo_path(s) for s in a.pending]
    bad = []
    for cmd, red in [*((c, None) for c in a.run), *a.red]:
        rc, out = shell(cmd)
        wrong = f'{red!r} is in the command itself, so it can be in any output' if red and red in cmd else verdict(rc, out, red)
        tail = '\n'.join(out.splitlines()[-12:])
        print(f"$ {cmd}\n{tail}\n-> exit {rc}, {'NOT as expected' if wrong else 'as expected'}{'' if red is None else ' (red)'}\n")
        if wrong:
            bad.append(f'{wrong}: {cmd}')
    if guard(a.tests_at):
        return 1
    files = changed()
    own_specs = tracks_specs()
    if specs := [p for s, p in files if is_new_spec(s, p) and not (own_specs and inside(p, scope))]:
        print(f"Left alone, new in specs/: {', '.join(specs)}\n")
        files = [(s, p) for s, p in files if p not in specs]
    mine = [p for _, p in files if inside(p, scope)]
    bad += [f'outside the scope: {s.strip()} {p}' for s, p in files if not inside(p, scope) and not inside(p, pending)]
    bad += [f'in both --scope and --pending: {p}: name a narrower --scope or --pending' for p in mine if inside(p, pending)]
    # Named one by one: a file that a command wrote looks just like one that belongs in the commit.
    listed = {repo_path(p) for p in a.new}
    bad += [f'--new {p}: not a new file in the scope (is it ignored?)' for p in sorted(listed - {p for s, p in files if (s == '??' or 'A' in s) and p in mine})]
    bad += [f'nested git repo: {p}: remove or ignore it' if p.endswith('/') else f'new file: {p}: remove or ignore it, or add --new {shlex.quote(p)} if it belongs in the commit'
            for s, p in files if (s == '??' or 'A' in s) and p in mine and p not in listed and not LOCKS.search(p)]
    if not mine:
        bad.append('no changes inside the scope')
    new = [p for s, p in files if s == '??' and p in mine and not p.endswith('/')]  # not a nested repo: git diff can fail on it

    def unstage():
        if new:
            run('git', 'reset', '-q', '--', *literal(new))
    if mine:
        try:
            if new:
                git('add', '-N', '--', *literal(new))
            shown = [p for p in mine if not LOCKS.search(p)]
            code = git_diff('HEAD', '--', *literal(shown)) if shown else ''
            bad += [f for f in flags('HEAD', '--', *literal(mine), allow=a.allow) if not (a.tests_change and f.startswith('test changed'))]
        finally:
            unstage()  # git checkout empties a file that is only announced
        print(code[:a.max_diff] + (f'\n[... diff cut at {a.max_diff} characters: read the rest with git diff (open new files yourself), or git show HEAD once it is committed]' if len(code) > a.max_diff else ''))
    if bad:
        print('\nREJECTED, nothing committed:\n' + '\n'.join(f'- {b}' for b in bad))
        return 1
    if not a.message:
        print('\nAll checks pass. Not committed: no -m.')
        return 0
    msg = [x for m in a.message for x in ('-m', m)]
    if new:
        git('add', '--', *literal(new))
    r = run('git', 'commit', '-q', *msg, '--', *literal(mine))
    if r.returncode:
        unstage()
        print(f'\nREJECTED, the commit failed:\n{(r.stdout + r.stderr).strip()[-1500:]}')
        return 1
    if guard(a.tests_at):
        print('The commit was made and is still there.')
        return 1
    print('\nCommitted ' + git('log', '-1', '--format=%h %s') + '\n' + git('show', '--stat', '--format=', 'HEAD'))
    return 0


def context(a):
    add = Path(a.add).resolve() if a.add else None
    os.chdir(git('rev-parse', '--show-toplevel'))
    ctx = context_file(git('branch', '--show-current') or git('rev-parse', '--short', 'HEAD'))
    span = f"{git('rev-parse', a.baseline)}..{git('rev-parse', 'HEAD')}"
    files = names(span)
    deps = [f'{p}: {s}{x.strip()}' for f in files if MANIFEST.search(f) for p, s, x in diff_lines(git_diff('-U0', span, '--', *literal([f]))) if x.strip()]
    locks = [f'{f} changed' for f in files if LOCKS.search(f)]
    new = {
        'Range': f'{span}\n\nDiff command: `git diff {span}`\n\n{git_diff("--stat", span)}',
        'Commits': git('log', '--no-color', '--format=%h %s%n%w(0,4,4)%b', span),
        'Dependency changes': '\n'.join((locks + deps)[:60] + ([f'(+{len(locks + deps) - 60} more lines)'] if len(locks + deps) > 60 else [])) or 'none found by file name',
        'Deploy and config changes': '\n'.join(f for f in files if DEPLOY.search(f)) or 'none found by file name',
    }
    merge_context(ctx, new, add)
    missing = [k for k in BY_HAND[:4] if k not in sections(ctx.read_text())]
    print(f'{ctx}\nFilled in: {", ".join(new)}. Still missing: {", ".join(missing) or "nothing"}.')
    print(git_diff('--stat', span).splitlines()[-1] if files else 'the range is empty')
    return 0


def plain_env(scratch):
    """The environment of the caller without an active virtualenv, conda environment or PYTHONPATH: they can hold the code of the checkout, and then no mutation is seen."""
    env = {k: v for k, v in command_env().items() if k not in ('VIRTUAL_ENV', 'CONDA_PREFIX', 'PYTHONPATH')}
    path = [x for x in env['PATH'].split(os.pathsep) if not any(os.path.exists(os.path.join(x, '..', y)) for y in ('pyvenv.cfg', 'conda-meta'))]
    for name in ('uv', 'uvx'):  # they can be installed in one
        if (tool := shutil.which(name, path=env['PATH'])) and not shutil.which(name, path=os.pathsep.join(path)):
            Path(scratch, name).mkdir()
            Path(scratch, name, name).symlink_to(os.path.abspath(tool))
            path.append(str(Path(scratch, name)))
    return env | {'PATH': os.pathsep.join(path)}


def leaves(body):
    end = body[-1]
    call = end.value.func if isinstance(end, ast.Expr) and isinstance(end.value, ast.Call) else None
    return isinstance(end, (ast.Return, ast.Raise, ast.Continue, ast.Break)) or getattr(call, 'attr', getattr(call, 'id', '')) in ('exit', '_exit')


def added_guards(baseline):
    """A mutation for each condition on a line the range adds that leaves early (return, raise, continue, break, exit) or filters
    a comprehension: it still runs, but never leaves, or lets everything through."""
    # Only these two forms, and only Python; other conditions, bounds and defaults go in mutate's list.
    todo = []
    for f in names(f'{baseline}..HEAD'):
        if not f.endswith('.py') or TEST.search(f):
            continue
        entry = git('ls-tree', '-z', 'HEAD', '--', f':(top,literal){f}').split('\0', 1)[0]
        if not entry.startswith('100'):  # skip deleted files, symlinks (120000), and submodules (160000)
            continue
        r = subprocess.run(['git', 'cat-file', '--filters', f'HEAD:{f}'], capture_output=True, check=False, env=command_env())
        if r.returncode:
            sys.exit(f"git cat-file --filters HEAD:{f} failed: {r.stderr.decode(errors='replace').strip()[:600]}")
        code = r.stdout
        added = set()
        for start, count in re.findall(r'^@@ -\S+ \+(\d+)(?:,(\d+))? @@', git_diff('-U0', f'{baseline}..HEAD', '--', f':(top,literal){f}', moves='--no-renames'), re.MULTILINE):
            added |= set(range(int(start), int(start) + int(count or 1)))
        try:
            enc, _ = tokenize.detect_encoding(io.BytesIO(code).readline)
            src = code.decode(enc)
            utf8 = src.encode('utf-8')
            tree = ast.parse(src)
        except (SyntaxError, ValueError, LookupError) as e:
            sys.exit(f'{f}: cannot read its guards: {e}')
        starts = [0]
        for line in utf8.splitlines(keepends=True):
            starts.append(starts[-1] + len(line))
        for node in ast.walk(tree):
            tests = [(node.test, 'and False')] if isinstance(node, ast.If) and leaves(node.body) else [(x, 'or True') for x in node.ifs] if isinstance(node, ast.comprehension) else []
            for x, off in tests:
                if added.isdisjoint(range(x.lineno, x.end_lineno + 1)):
                    continue
                a, b = starts[x.lineno - 1] + x.col_offset, starts[x.end_lineno - 1] + x.end_col_offset
                text = ' '.join(utf8[a:b].decode('utf-8', errors='replace').split())
                mutated_src = (utf8[:a] + b'((' + utf8[a:b] + b') ' + off.encode() + b')' + utf8[b:]).decode('utf-8')
                ast.parse(mutated_src)
                new_bytes = mutated_src.encode(enc)
                todo.append({'file': f, 'old': code.decode(errors='surrogateescape'), 'what': f"line {x.lineno}: {'guard' if off == 'and False' else 'filter'} off: {text[:80]}",
                             'new': new_bytes.decode(errors='surrogateescape')})
    return sorted(todo, key=lambda m: (m['file'], int(m['what'].split()[1][:-1])))


def mutate(a):
    root = git('rev-parse', '--show-toplevel')
    mut_file = str(Path(a.file).resolve()) if a.cmd == 'mutate' else None
    os.chdir(root)
    trees = [Path(x) for x in re.findall(r'^worktree (.+)$', git('worktree', 'list', '--porcelain'), re.MULTILINE)]
    if dirty := [p for s, p in changed(root) if not is_new_spec(s, p)]:
        print(f'WARNING: the copies are made from HEAD, without {len(dirty)} uncommitted files')
    if a.cmd == 'guards':
        todo = added_guards(a.baseline)
    else:
        try:
            todo = json.loads(read(mut_file))
        except ValueError as e:
            sys.exit(f'{a.file} is not JSON: {e}')
    if a.cmd == 'guards' and not todo:
        print(f'{a.baseline}..HEAD adds no guard or filter in a Python file')
        return 0
    if not isinstance(todo, list) or not todo or not all(isinstance(m, dict) and all(isinstance(m.get(k), str) for k in ('file', 'old', 'new')) for m in todo):
        sys.exit(f'{a.file} must be a list with at least one {{"file": path, "old": text, "new": text}}')
    for link in a.link:
        real = Path(root) / link
        if Path(link).is_absolute() or '..' in Path(link).parts or not real.exists():
            sys.exit(f'--link {link}: not a path inside the repo, from its root')
        if (real / 'pyvenv.cfg').exists():
            sys.exit(f'--link {link}: a linked virtualenv runs the real code, and uv changes it. Leave it out: uv run makes one in the copy')
        inner = real.resolve()
        own = []
        for d, folders, others in os.walk(inner):
            for x in (Path(d) / n for n in folders + others if os.path.islink(os.path.join(d, n))):
                to = x.resolve()
                if not to.is_relative_to(inner) and any(to.is_relative_to(t) and 'node_modules' not in to.relative_to(t).parts for t in trees):
                    own.append(str(x.relative_to(inner)))
        if direct := [x for x in own if x.count('/') == x.startswith('@')]:
            sys.exit(f"--link {link}: {direct[0]} in it is a link to this repo's own code, so mutations there would not be seen. "
                     'Leave it out and install in the copy, as part of --run')
        if own:  # pnpm keeps such links in .pnpm for packages that don't name what they import
            print(f"WARNING: {link}/{own[0]} links to this repo's own code: a package that finds it there does not see the mutations")
    if Path(a.cwd).is_absolute() or '..' in Path(a.cwd).parts or not (Path(root) / a.cwd).is_dir():
        sys.exit(f'--cwd {a.cwd}: not a folder inside the repo, from its root')
    if a.jobs < 1:
        sys.exit('--jobs must be at least 1')

    # All copies in one folder, so that a thread can't start another after stop() has removed it.
    with STARTING:
        park()
        scratch = tempfile.TemporaryDirectory(prefix='orch-mutate-', ignore_cleanup_errors=True)  # removed at exit
        COPIES.add(scratch.name)
    env = plain_env(scratch.name)

    def trial(m):
        with tempfile.TemporaryDirectory(dir=scratch.name, ignore_cleanup_errors=True) as d:
            top = Path(d).resolve() / 'copy'
            # Not git archive: that leaves out export-ignore files.
            index = f'GIT_INDEX_FILE={shlex.quote(d)}/index git -C {shlex.quote(root)}'
            rc, out = shell(f'{index} read-tree HEAD && {index} checkout-index -a --prefix={shlex.quote(str(top))}/')
            if rc != 0:
                return 'ERROR', f'copying HEAD failed: {out[-200:]}'
            for link in a.link:
                target = top / link
                if target.exists():
                    return 'ERROR', f'--link {link}: git tracks it, so the copy has it already'
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(Path(root) / link)
            if m:
                f = (top / m['file']).resolve()
                if not f.is_relative_to(top):
                    return 'ERROR', 'file must be a path inside the repo, from its root'
                if not f.is_file():
                    return 'ERROR', 'no such file in HEAD'
                old, new, code = m['old'].encode(errors='surrogateescape'), m['new'].encode(errors='surrogateescape'), f.read_bytes()
                if code.count(old) != 1:
                    return 'ERROR', f'the old text occurs {code.count(old)} times, not once'
                f.write_bytes(code.replace(old, new))
            if not (top / a.cwd).is_dir():
                return 'ERROR', f'--cwd {a.cwd}: not in HEAD, commit it first'
            rc, out = shell(a.run, cwd=top / a.cwd, timeout=a.timeout, env=env)
            last = out.splitlines()[-1][:160] if out else ''
            return 'TIMEOUT' if rc is None else 'KILLED' if rc else 'SURVIVED', last

    # As many unmodified copies at once as there will be mutations: tests that share a port or a file fail here, not below.
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        plain = list(pool.map(trial, [None] * min(a.jobs, len(todo))))
    failed = [last for state, last in plain if state != 'SURVIVED']
    print(f'unmodified: {"FAILS" if failed else "passes"} | {(failed or [plain[0][1]])[0]}')
    if failed:
        print('The command fails without any mutation, so it proves nothing. Fix it first (does the copy need --link node_modules?). '
              'It runs without your active virtualenv, conda environment and PYTHONPATH, as they can hold the real code: uv run makes a virtualenv in the copy.'
              + (f' {len(failed)} of {len(plain)} copies failed when run at once: if they share a port, a database or a file, use --jobs 1.' if len(plain) > 1 else ''))
        return 1
    alive = 0
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        for m, (state, last) in zip(todo, pool.map(trial, todo), strict=True):
            alive += state != 'KILLED'
            what = m.get('what') or f"{m['old'].strip()[:60]!r} -> {m['new'].strip()[:60]!r}"
            print(f"{state:8} {m['file']}: {what} | {last}")
    print(f'{len(todo) - alive} of {len(todo)} killed')
    return 1 if alive else 0


def glob_match(path, patterns, stars_only=False):
    """GitHub's workflow filter: * stays in one folder, ** does not, ? + and [] work as in a regex, a later !pattern takes a
    match back. With stars_only, only * and ** are special: a path can hold the others."""
    special = {'**/': '(?:.*/)?', '**': '.*', '*': '[^/]*'}
    hit = False
    for p in patterns:
        neg = p.startswith('!')
        parts = re.findall(r'\*\*/|\*\*|\*' + ('' if stars_only else r'|\\.|\[[^\]]+\]|[?+]') + '|.', p.removeprefix('!'))
        rx = ''.join(special.get(x) or (re.escape(x[-1]) if stars_only or x[0] not in '[?+' or x == '[' else x) for x in parts)
        try:
            match = re.fullmatch(rx, path)
        except re.error:
            match = not neg  # better a workflow too many than one that is missed
        if match:
            hit = not neg
    return hit


def workflows(files, base):
    """([path], [text]): the workflows a PR with these files starts, with the local files they use, and the others with their triggers."""
    import yaml

    def some(value):
        return [value] if isinstance(value, str) else value or []

    def starts(rule):
        events = {'opened', 'synchronize', 'reopened', 'ready_for_review'}
        return ((not rule.get('types') or events & set(some(rule['types'])))
                and ('branches' not in rule or glob_match(base, some(rule['branches'])))
                and ('branches-ignore' not in rule or not glob_match(base, some(rule['branches-ignore'])))
                and ('paths' not in rule or any(glob_match(f, some(rule['paths'])) for f in files))
                and ('paths-ignore' not in rule or not all(glob_match(f, some(rule['paths-ignore'])) for f in files)))

    todo, others = [], []
    for path in sorted([*Path('.github/workflows').glob('*.yml'), *Path('.github/workflows').glob('*.yaml')]):
        try:
            doc = yaml.safe_load(path.read_text())
        except yaml.YAMLError as e:
            print(f'NOT CHECKED: {path}: {str(e).splitlines()[0]}')
            continue
        doc = doc if isinstance(doc, dict) else {}
        on = doc.get('on', doc.get(True))  # YAML 1.1 reads the key on as true
        on = {on: None} if isinstance(on, str) else dict.fromkeys(on) if isinstance(on, list) else on or {}
        if 'pull_request' in on and starts(on['pull_request'] or {}):
            todo.append(path)
        else:
            others.append(f"{path} ({', '.join(map(str, on))})")
    used = []
    while todo:
        path = todo.pop(0)
        if path in used:
            continue
        used.append(path)
        for ref in re.findall(r'''^[^#\n]*?\buses:\s*["']?\./([^\s"'#,}]*)''', path.read_text(), re.MULTILINE):
            options = [Path(ref), Path(ref) / 'action.yml', Path(ref) / 'action.yaml']
            todo += [x for x in options if x.is_file()][:1]
    return used, others


def overlaps(files, here):
    """[(pr, shared files)] of the other open PRs, or None when they could not be read."""
    most = 1000
    prs = gh_json('pr', 'list', '--state', 'open', '--limit', str(most), '--json',
                  'number,title,author,headRefName,isCrossRepository,changedFiles,files')
    if prs is None:
        return None
    if len(prs) == most:
        print(f'NOT CHECKED: open PRs after the newest {most}')
    me = gh_login() if prs else ''
    if prs and not me:
        print('NOT CHECKED: could not read your GitHub login, so any of these PRs can be yours')
    found = []
    for p in prs:
        if p['headRefName'] == here and (author(p) == me or not p.get('isCrossRepository')):
            continue
        p['mine'] = author(p) == me if me else None
        paths = {f['path'] for f in p['files']}
        # gh lists 100 files at most, and only the new name of a renamed one
        if p.get('changedFiles', 0) > len(paths) or len(paths) >= 100 or any(f.get('changeType') == 'RENAMED' for f in p['files']):
            r = run('gh', 'api', '--paginate', f"repos/{{owner}}/{{repo}}/pulls/{p['number']}/files", '-q', '.[] | .filename, (.previous_filename // empty)')
            paths |= set(r.stdout.splitlines()) if r.returncode == 0 else set()
            if r.returncode:
                print(f"PARTLY READ: #{p['number']} {p['title'][:70]}: its renamed files, or those after the first 100, were not compared")
        if both := sorted(paths & set(files)):
            found.append((p, both))
    return found


def version(ref, f):
    """The version of the package itself in a manifest, not that of a dependency."""
    text = try_git('show', f'{ref}:{f}').removeprefix(chr(0xFEFF))  # a byte order mark
    if f.endswith('.yaml'):
        found = re.search(r'''^version:\s*["']?([^"'\s]+)''', text, re.MULTILINE)
        return found and found[1]
    try:
        data = (tomllib if f.endswith('.toml') else json).loads(text)
    except ValueError:
        return None
    for path in ((), ('project',), ('package',), ('workspace', 'package'), ('tool', 'poetry')):
        at = data
        for key in (*path, 'version'):
            at = at.get(key) if isinstance(at, dict) else None
        if isinstance(at, str):
            return at
    return None


def finish(a):
    os.chdir(git('rev-parse', '--show-toplevel'))
    if guard(a.tests_at):
        return 1
    bad = []
    if run('git', 'fetch', '-q', 'origin').returncode:
        bad.append('git fetch failed: the base and the PRs below may be old')
    base = pick_base(a.base)
    name = base.removeprefix('origin/')
    fork = git('merge-base', base, 'HEAD')
    files = names(f'{fork}..HEAD')
    print(f"Base: {base}, {git('rev-list', '--count', f'HEAD..{base}')} commits ahead. {len(files)} files changed since {fork[:9]}.")
    mine = set(git('rev-list', f'{a.baseline}..HEAD').split())
    print('Commits a PR would hold (* = before this run):')
    for line in git('log', '--format=%H %h %an: %s', f'{base}..HEAD').split('\n'):
        if not line:
            continue
        sha, rest = line.split(' ', 1)
        print(f"  {' ' if sha in mine else '*'} {rest}")

    if not files:
        bad.append(f'no file differs from {base}: is this branch already merged, or the wrong base?')
    m = run('git', '-c', 'core.quotePath=false', 'merge-tree', '--write-tree', '--name-only', '--no-messages', base, 'HEAD')
    if m.returncode:
        bad.append('conflicts with the base: ' + ', '.join(m.stdout.split('\n')[1:]).strip(', '))
    for s, p in changed():
        if not is_new_spec(s, p):
            bad.append(f'uncommitted: {s.strip()} {p}')
        elif tracks_specs():
            print(f"NOTE: new in specs/: {p}: commit it if it belongs to this change, else leave it and tell the user. Don't remove it")
    bad += [f'spec committed: {f}' for f in files if f.startswith('specs/') and not tracks_specs(fork)]
    bad += [x for x in flags(f'{fork}..HEAD', allow=a.allow) if not x.startswith('test changed')]
    for f in files:
        if (MANIFEST.search(f) and f.endswith(('.toml', '.json'))) or f.endswith(('Chart.yaml', 'plugin.json')):
            now, was, tip = (version(r, f) for r in ('HEAD', fork, base))
            if now and was and tip and now != was and now == tip:
                bad.append(f'{f}: version {now} is already on the base, so the bump releases nothing')

    same = overlaps(files, git('branch', '--show-current'))
    if same is not None:
        print(f'\nOpen PRs on the same files: {len(same) or "none"}')
        for p, both in same[:15]:
            if run('git', 'fetch', '-q', 'origin', f"pull/{p['number']}/head").returncode:
                state = 'NOT CHECKED: fetch failed'
            else:
                t = run('git', '-c', 'core.quotePath=false', 'merge-tree', '--write-tree', '--name-only', '--no-messages', 'FETCH_HEAD', 'HEAD')
                state = 'merges cleanly' if t.returncode == 0 else 'CONFLICTS in ' + ', '.join(t.stdout.strip().split('\n')[1:][:5])
            print(f"  #{p['number']} {p['title'][:70]} | {', '.join(both[:4])}{f' (+{len(both) - 4})' if len(both) > 4 else ''} | {state}"
                  + ('' if p['mine'] else f" | {'OWNER NOT CHECKED' if p['mine'] is None else 'NOT YOURS'} (by {author(p)}): read its diff, do not run its code"))
        if len(same) > 15:
            print(f'  and {len(same) - 15} more, NOT CHECKED: ' + ', '.join(f"#{p['number']}" for p, _ in same[15:]))
    rules = gh_json('api', f'repos/{{owner}}/{{repo}}/rules/branches/{name}')
    if rules is not None:
        need = [c['context'] for r in rules if r['type'] == 'required_status_checks' for c in r['parameters']['required_status_checks']]
        print(f"Required checks on {name}: {', '.join(need) or 'none in its rulesets'}")

    used, others = workflows(files, name)
    if bad:  # above the workflows, which can be long
        print('\nFIX:\n' + '\n'.join(f'- {b}' for b in bad))
    print(f"\nWorkflows this diff starts, with the local files they use: {len(used) or 'none'}")
    if others:
        print('The others, with their triggers (a push or pull_request_target can start them too: read those):\n' + '\n'.join(f'  {x}' for x in others))
    for path in used:
        text = path.read_text().rstrip()
        print(f'\n--- {path}\n{text[:MAX_WORKFLOW]}' + (f'\n[... cut at {MAX_WORKFLOW} characters: read the rest in the file]' if len(text) > MAX_WORKFLOW else ''))
    return 1 if bad else 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    tests_at = 'fail unless this is the recorded commit of the protected tests'
    s = sub.add_parser('start')
    where = s.add_mutually_exclusive_group(required=True)
    where.add_argument('--branch', help='make a worktree with this new branch at <main checkout>/<branch>')
    where.add_argument('--here', action='store_true', help='keep working on the current feature branch')
    where.add_argument('--pr', help="work on your PR's branch")
    s.add_argument('--base', help='default: origin/development, else the default branch')
    s.add_argument('--spec')
    s.add_argument('--intent', help='markdown to add to the Intent section')
    s.add_argument('--new-task', action='store_true', help='move the context file aside and start a new one: it is about an earlier task on this branch')
    s.add_argument('--trust', action='append', default=[], help='email or GitHub login of someone whose code the user says is safe')
    s.add_argument('--keep-session', action='store_true', help='start even when the session is already large')
    s = sub.add_parser('accept')
    s.add_argument('--scope', nargs='+', action='extend', required=True, help='files, folders or globs of files (packages/*/src/**) the brief allowed')
    s.add_argument('--pending', nargs='+', action='extend', default=[], help='scope of subtasks that are still running in this worktree')
    s.add_argument('--run', action='append', default=[], help='must pass')
    s.add_argument('--red', action='append', default=[], nargs=2, metavar=('CMD', 'TEXT'), help='must fail with this text in its output: a new test before its implementation')
    s.add_argument('--new', nargs='+', action='extend', default=[], help='each new file that belongs in the commit')
    s.add_argument('--tests-change', action='store_true', help='the brief asked to change, move or delete lines of existing tests')
    s.add_argument('--allow', action='append', default=[], help='text of a skipped test or leftover that is meant to be there')
    s.add_argument('--tests-at', metavar='SHA', help=tests_at)
    s.add_argument('--max-diff', type=int, default=20000)
    s.add_argument('-m', '--message', action='append', default=[], help='commit when every check passes; repeat for the body')
    s = sub.add_parser('context')
    s.add_argument('baseline')
    s.add_argument('--add', help='markdown file whose ## sections go into the context file')
    for cmd in ('mutate', 'guards'):
        s = sub.add_parser(cmd)
        if cmd == 'mutate':
            s.add_argument('file', help='[{"file": path, "old": text that occurs once, "new": text}, ...]')
        else:
            s.add_argument('baseline', help='the commit before the change')
        s.add_argument('--run', required=True, help='the tests that must notice')
        s.add_argument('--cwd', default='.', help='folder to run in, from the repo root')
        s.add_argument('--link', nargs='+', action='extend', default=[], help='ignored folders the copies need, such as node_modules')
        s.add_argument('--jobs', type=int, default=4, help='copies to test at once: 1 when the tests share a port or a file')
        s.add_argument('--timeout', type=int, default=600)
    s = sub.add_parser('finish')
    s.add_argument('baseline')
    s.add_argument('--base')
    s.add_argument('--tests-at', metavar='SHA', help=tests_at)
    s.add_argument('--allow', action='append', default=[], help='text of a skipped test or leftover that is meant to be there')
    s = sub.add_parser('tests', description='Check, record, correct or release the protected tests.')
    mode = s.add_mutually_exclusive_group()
    mode.add_argument('--tests-at', metavar='SHA', help=tests_at)
    mode.add_argument('--pin', metavar='SHA', help='record PATHs, as they are at this HEAD, as read-only')
    mode.add_argument('--correct', metavar='SHA', help='record the version the user approved, committed on its own as this HEAD')
    mode.add_argument('--release', action='store_true', help='end the protection, as the user approved')
    s.add_argument('--reason', help='with --correct or --release: what the user approved, and why')
    s.add_argument('paths', nargs='*', metavar='PATH', help='with --pin or --correct: every protected file, from the repo root')
    a = p.parse_args(argv)
    if a.cmd == 'tests' and (a.reason is not None and a.correct is None and not a.release or a.paths and a.pin is None and a.correct is None):
        s.error('--reason goes with --correct or --release, and paths with --pin or --correct')
    on_signals(stop)
    sys.stdout = Output(sys.stdout)
    code = {'start': start, 'accept': accept, 'context': context, 'mutate': mutate, 'guards': mutate, 'finish': finish, 'tests': tests}[a.cmd](a)
    park()
    return code


if __name__ == '__main__':
    sys.exit(main())
