#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""The bookkeeping of /orchestrate, one call per step.

    uv run --script orch.py start (--branch feat/slug | --here | --pr N) [--base REF] [--spec FILE] [--intent FILE]
    uv run --script orch.py accept --scope PATH... [--run CMD]... [--red CMD]... [--pending PATH...] [--allow TEXT]... [-m MSG]...
    uv run --script orch.py context BASELINE [--add FILE]
    uv run --script orch.py mutate FILE.json --run CMD [--cwd DIR] [--link PATH...] [--jobs N]
    uv run --script orch.py finish BASELINE [--base REF] [--allow TEXT]...

start makes or finds the worktree and the review context file. accept checks one subtask's changes and commits them.
context fills in the parts of the context file that git knows. mutate breaks the code in scratch copies and reports
which tests notice. finish checks the branch against the base, the open PRs and the CI workflows.
Nothing here pushes, or writes to GitHub. Exit 1: something must be fixed. Exit 3: the PR is someone else's.
Exit 4: the session is too large to start in.
"""
import argparse
import concurrent.futures
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

BIG_SESSION = 100_000  # tokens; every later turn reads them again
SPEC_PARTS = ('Goals', 'Non-goals', 'Constraints', 'Acceptance criteria', 'Test seams', 'Defaults')
LOCKS = re.compile(r'(^|/)(uv\.lock|poetry\.lock|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|Cargo\.lock|go\.sum)$')
MANIFEST = re.compile(r'(^|/)(pyproject\.toml|package\.json|requirements[\w.-]*\.txt|Cargo\.toml|go\.mod)$')
DEPLOY = re.compile(r'(^|/)(\.github/workflows/|k8s/|deploy/|charts?/|Dockerfile|[\w.-]*compose[\w.-]*\.ya?ml|\.env\.[\w.-]*(example|sample))')
TEST = re.compile(r'(^|/)(tests?|__tests__|e2e)/|(^|/)test_[^/]*$|[._-](test|spec)\.\w+$|_test\.\w+$')
SKIP = re.compile(r'pytest\.mark\.(skip\b|xfail)|pytest\.skip\(|unittest\.skip\b|\b(it|test|describe)\.(skip|only|todo)\b|\bx(it|describe)\(|t\.Skip\(|#\[ignore')
ASSERT = re.compile(r'\bassert|\bexpect\(|\bdef test_|\b(it|test)\(|\.assert\w*\(')
SETUP = re.compile(r'(sudo\s+)?apt(-get)?\s|git config --global|npm cache|(npx |pnpm |yarn |uv run |python -m )*playwright install|docker pull|'
                   r'set [-+]|(echo|printf)\b.*GITHUB_(PATH|ENV|OUTPUT)')
RUNNER = re.compile(r'\$\{\{|\$\{?(GITHUB_|RUNNER_|(EVENT|BASE|HEAD)\b)')
LEFTOVER = re.compile(r'\[?DEBUG-[0-9a-f]{4}\b|^(<{7}|>{7}) |\bponytail:')


def run(*cmd, cwd=None):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=False, cwd=cwd, errors='replace')
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, '', f'{cmd[0]} is not installed')


def git(*args, cwd=None):
    r = run('git', '-c', 'core.quotePath=false', *args, cwd=cwd)
    if r.returncode:
        sys.exit(f"git {' '.join(args[:4])} failed: {r.stderr.strip()[:600]}")
    return r.stdout.strip('\n')


def git_diff(*args):
    """A diff in the format diff_lines reads, whatever the user's git settings are."""
    return git('diff', '--no-color', '--no-ext-diff', '--no-textconv', '-M', '--src-prefix=a/', '--dst-prefix=b/', *args)


def names(span, *opts):
    """The changed files, with both sides of a rename."""
    return [f for f in git('diff', '--no-renames', '--name-only', '-z', *opts, span).split('\0') if f]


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
    return run('gh', 'api', 'user', '-q', '.login').stdout.strip()


def author(pr):
    return (pr.get('author') or {}).get('login') or 'unknown'


def pick_base(name):
    refs = [f'origin/{name}', name] if name else ['origin/development', try_git('symbolic-ref', '--short', 'refs/remotes/origin/HEAD'),
                                                  'origin/main', 'origin/master']
    for ref in filter(None, refs):
        if try_git('rev-parse', '-q', '--verify', ref + '^{commit}'):
            return ref
    sys.exit(f"no such base: {name or 'origin has no development, main or master'}")


def changed(cwd=None):
    """[(status, path)] of uncommitted files, both sides of a rename, without new files in specs/."""
    rows = git('status', '--porcelain', '-z', '--no-renames', '--untracked-files=all', cwd=cwd).split('\0')
    return [(r[:2], r[3:]) for r in rows if r and not (r[3:].startswith('specs/') and (r[:2] == '??' or 'A' in r[:2]))]


def context_file(branch):
    common = git('rev-parse', '--path-format=absolute', '--git-common-dir')
    return Path(common) / 'review-context' / f"{branch.replace('/', '-')}.md"


def fences(text):
    """(line, the code fence that is open after it, or '')"""
    fence = ''
    for line in text.split('\n'):
        if m := re.match(r' {0,3}(`{3,}|~{3,})(.*)$', line):
            if not fence:
                fence = m[1]
            elif m[1].startswith(fence) and not m[2].strip():
                fence = ''
        yield line, fence


def sections(text):
    """{heading: body} of the ## sections, ignoring # lines inside code fences. Text above the first one is under ''."""
    found, name = {'': []}, ''
    for line, fence in fences(text):
        if not fence and line.startswith('## '):
            name = line[3:].strip()
            found.setdefault(name, [])
        else:
            found[name].append(line)
    return {k: '\n'.join(v).strip() for k, v in found.items() if k or ''.join(v).strip()}


def closed(text):
    """The text with its last code fence closed, so that it can't swallow the next section."""
    *_, (_, fence) = fences(text)
    return f'{text}\n{fence}' if fence else text


def merge_context(ctx, new, add=None, only_intent=False):
    """Put new sections in the context file. Those of the file add replace the old ones, but its Intent and the text above
    its first heading are added to the old Intent. With only_intent, a file without an Intent section is all Intent."""
    old = sections(ctx.read_text()) if ctx.exists() else {}
    more = sections(read(add)) if add else {}
    if only_intent and 'Intent' not in more:
        more = {'Intent': '\n\n'.join(f'### {k}\n\n{closed(v)}' if k else closed(v) for k, v in more.items())}
    top = old.pop('', '')
    parts = (old.pop('Intent', ''), new.pop('Intent', ''), more.pop('', ''), more.pop('Intent', ''))
    intent = '\n\n'.join(closed(x) for x in parts if x and x != 'none given')
    body = {'Intent': intent or 'none given'} | new | {**old, **more, **new}
    ctx.parent.mkdir(exist_ok=True)
    ctx.write_text('\n\n'.join([*([top] if top else []), *(f'## {k}\n\n{closed(v)}' for k, v in body.items())]) + '\n')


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


def not_yours(pr):
    print(f"STOP: PR #{pr['number']} by {author(pr)} is not yours: use /review-pr. Building it would run its code here.")
    return 3


def start(a):
    spec = Path(a.spec).resolve() if a.spec else None
    text = read(spec) if spec else ''
    if a.intent:
        read(a.intent)
    size = session_tokens()
    if spec and size > BIG_SESSION and not a.keep_session:
        print(f'STOP: this session holds {size // 1000}k tokens, and every turn of the build reads them again. The spec has what '
              f'the build needs.\nAsk whether to run /clear and start again with {spec}, or to go on here (--keep-session).')
        return 4
    fetched = run('git', 'fetch', '-q', 'origin')
    here = Path(git('rev-parse', '--show-toplevel'))
    branch, base_name = a.branch, a.base
    if a.pr:
        pr = gh_json('pr', 'view', a.pr, '--json', 'number,author,headRefName,baseRefName,isCrossRepository')
        me = gh_login()
        if not pr or not me:
            sys.exit('could not read the PR and its author, so nothing was started')
        if author(pr) != me:
            return not_yours(pr)
        if pr['isCrossRepository']:
            sys.exit(f"PR #{pr['number']} is yours, but its branch is on your fork: run gh pr checkout {pr['number']}, then start --here")
        branch, base_name = pr['headRefName'], base_name or pr['baseRefName']
    base = pick_base(base_name)
    if a.here:
        branch = try_git('branch', '--show-current')
        if not branch or branch in (base.removeprefix('origin/'), 'main', 'master', 'development'):
            sys.exit(f"--here needs a feature branch, not {branch or 'a detached HEAD'}: pass --branch")
        # Another PR can have the same branch name: it only counts when its commits are in this branch.
        prs = gh_json('pr', 'list', '--head', branch, '--state', 'open', '--json', 'number,author,commits')
        here_shas = set(git('rev-list', f'{base}..HEAD').split())
        held = [pr for pr in prs or [] if here_shas & {c['oid'] for c in pr.get('commits') or []}]
        me = gh_login() if held else ''
        if theirs := next((pr for pr in held if author(pr) != me), None):
            return not_yours(theirs)
        tree = here
    else:
        trees = dict(re.findall(r'^worktree (.+)\n(?:HEAD .+\n)?branch refs/heads/(.+)$', git('worktree', 'list', '--porcelain'), re.MULTILINE))
        tree = next((Path(p) for p, b in trees.items() if b == branch), None)
        if tree and not a.pr:
            sys.exit(f'branch {branch} is already checked out in {tree}: pick another name, or run this there with --here')
        if not tree:
            main = Path(git('worktree', 'list', '--porcelain').split('\n')[0].removeprefix('worktree '))
            tree = main / branch
            new = [] if a.pr else ['--no-track', '-b', branch]
            git('worktree', 'add', '-q', *new, str(tree), branch if a.pr else base)
    if dirty := changed(tree):
        print(f'STOP: uncommitted changes in {tree}. Ask how to handle them:\n' + '\n'.join(f'  {s} {p}' for s, p in dirty[:20]))
        return 1
    head = git('rev-parse', 'HEAD', cwd=tree)
    print(f'Worktree: {tree}\nBranch: {branch}\nBaseline: {head}')
    print(f"Base: {base}, {git('rev-list', '--count', f'{head}..{base}')} commits ahead of the baseline"
          + (' (FETCH FAILED, may be old)' if fetched.returncode else ''))
    if a.pr and (n := try_git('rev-list', '--count', f'{head}..origin/{branch}')) not in ('', '0'):
        print(f'WARNING: origin/{branch} has {n} commits this worktree lacks: fast-forward first')
    ctx = context_file(branch)
    existed = ctx.exists()
    before = sections(ctx.read_text()).get('Intent', '') if existed else ''
    parts = sections(text)
    intent = [f'Baseline: {head}']
    if spec:
        intent += [f'Spec: {spec}', *(f'### {k}\n\n{closed(parts[k])}' for k in SPEC_PARTS if parts.get(k))]
    merge_context(ctx, {'Intent': '\n\n'.join(x for x in intent if x not in before)}, a.intent, only_intent=True)
    print(f"Context file: {ctx} ({'existed: read it' if existed else 'new'}{', spec sections copied' if spec else ''}{', your intent added' if a.intent else ''})")
    if spec and not parts.get('Acceptance criteria'):
        print('WARNING: the spec has no "Acceptance criteria" section')
    return 0


def repo_path(p):
    """A scope entry as git names it, seen from the repo root."""
    p = Path(p)
    return os.path.relpath(p.parent.resolve() / p.name if p.is_absolute() else p)


def inside(path, scope):
    return any(s == '.' or path == s or path.startswith(s + '/') or glob_match(path, [s]) for s in scope)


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


def flags(diff, allow=()):
    """Lines that make a test weaker, or that must not be committed. allow: texts of skips and leftovers that are meant to be there."""
    rows = list(diff_lines(diff))
    added = {(p, x.strip()) for p, s, x in rows if s == '+'}
    found = []
    for p, s, x in rows:
        if s == '+' and TEST.search(p) and SKIP.search(x):
            found.append(f'test skipped: {p}: {x.strip()[:140]}')
        if s == '+' and not p.endswith('.md') and LEFTOVER.search(x):
            found.append(f'leftover: {p}: {x.strip()[:140]}')
        if s == '-' and TEST.search(p) and ASSERT.search(x) and (p, x.strip()) not in added:
            found.append(f'check removed or changed: {p}: {x.strip()[:140]}')
    return [f for f in found if f.startswith('check removed') or not any(t.strip() and t in f for t in allow)]


def shell(cmd, cwd=None, timeout=1800):
    """(exit code or None on a timeout, last lines of output)"""
    p = subprocess.Popen(['bash', '-o', 'pipefail', '-c', cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         text=True, errors='replace', cwd=cwd, start_new_session=True)
    try:
        out = p.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired:
        return None, f'timed out after {timeout} s'
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(p.pid, signal.SIGKILL)  # what the command started must not outlive it
        p.wait()
    return p.returncode, '\n'.join(out.strip().splitlines()[-12:])


def accept(a):
    os.chdir(git('rev-parse', '--show-toplevel'))
    scope, pending = [repo_path(s) for s in a.scope], [repo_path(s) for s in a.pending]
    bad = []
    # First the commands: they can write files too, such as a lockfile.
    for cmd, red in [*((c, False) for c in a.run), *((c, True) for c in a.red)]:
        rc, tail = shell(cmd)
        ok = rc not in (0, None, 126, 127) if red else rc == 0  # 126 and 127: the command itself could not run
        print(f"$ {cmd}\n{tail}\n-> exit {rc}, {'as expected' if ok else 'NOT as expected'}{' (red)' if red else ''}\n")
        if not ok:
            bad.append(f"{'should fail but passes' if red and rc == 0 else 'could not run' if red else 'fails'}: {cmd}")
    files = changed()
    mine = [p for _, p in files if inside(p, scope)]
    bad += [f'outside the scope: {s.strip()} {p}' for s, p in files if not inside(p, scope) and not inside(p, pending)]
    if not mine:
        bad.append('no changes inside the scope')
    if mine:
        if new := [p for s, p in files if s == '??' and p in mine]:
            git('add', '-N', '--', *literal(new))
        diff = git_diff('HEAD', '--', *literal(mine))
        shown = [p for p in mine if not LOCKS.search(p)]
        code = git_diff('HEAD', '--', *literal(shown)) if shown else ''
        bad += [f for f in flags(diff, a.allow) if not (a.tests_change and f.startswith('check removed'))]
        print(code[:a.max_diff] + (f'\n[... diff cut at {a.max_diff} characters: read the rest with git diff]' if len(code) > a.max_diff else ''))
    if bad:
        print('\nREJECTED, nothing committed:\n' + '\n'.join(f'- {b}' for b in bad))
        return 1
    if not a.message:
        print('\nAll checks pass. Not committed: no -m.')
        return 0
    msg = [x for m in a.message for x in ('-m', m)]
    r = run('git', 'commit', '-q', *msg, '--', *literal(mine))
    if r.returncode:
        print(f'\nREJECTED, the commit failed:\n{(r.stdout + r.stderr).strip()[-1500:]}')
        return 1
    print('\nCommitted ' + git('log', '-1', '--format=%h %s') + '\n' + git('show', '--stat', '--format=', 'HEAD'))
    return 0


def context(a):
    os.chdir(git('rev-parse', '--show-toplevel'))
    ctx = context_file(git('branch', '--show-current') or git('rev-parse', '--short', 'HEAD'))
    span = f"{git('rev-parse', a.baseline)}..{git('rev-parse', 'HEAD')}"
    files = names(span)
    deps = [f'{p}: {s}{x.strip()}' for f in files if MANIFEST.search(f) for p, s, x in diff_lines(git_diff('-U0', span, '--', *literal([f]))) if x.strip()]
    locks = [f'{f} changed' for f in files if LOCKS.search(f)]
    new = {
        'Range': f'{span}\n\nDiff command: `git diff {span}`\n\n{git_diff("--stat", span)}',
        'Commits': git('log', '--no-color', '--format=%h %s%n%w(0,4,4)%b', span),
        'Dependency changes': '\n'.join((deps + locks)[:60]) or 'none',
        'Deploy and config changes': '\n'.join(f for f in files if DEPLOY.search(f)) or 'none',
    }
    merge_context(ctx, new, a.add)
    missing = [k for k in ('Callers', 'Wrapping control flow', 'Sibling files', 'Dependency source') if k not in sections(ctx.read_text())]
    print(f'{ctx}\nFilled in: {", ".join(new)}. Still missing: {", ".join(missing) or "nothing"}.')
    print(git_diff('--stat', span).splitlines()[-1] if files else 'the range is empty')
    return 0


def mutate(a):
    root = git('rev-parse', '--show-toplevel')
    if dirty := changed(root):
        print(f'WARNING: the copies are made from HEAD, without {len(dirty)} uncommitted files')
    try:
        todo = json.loads(read(a.file))
    except ValueError as e:
        sys.exit(f'{a.file} is not JSON: {e}')
    if not isinstance(todo, list) or not todo or not all(isinstance(m, dict) and all(isinstance(m.get(k), str) for k in ('file', 'old', 'new')) for m in todo):
        sys.exit(f'{a.file} must be a list with at least one {{"file": path, "old": text, "new": text}}')
    for link in a.link:
        real = Path(root) / link
        if Path(link).is_absolute() or '..' in Path(link).parts or not real.exists():
            sys.exit(f'--link {link}: not a path inside the repo, from its root')
        if (real / 'pyvenv.cfg').exists():
            sys.exit(f'--link {link}: a linked virtualenv runs the real code, and uv changes it. Leave it out: uv run makes one in the copy')

    def trial(m):
        with tempfile.TemporaryDirectory(prefix='orch-mutate-', ignore_cleanup_errors=True) as d:
            top = Path(d).resolve()
            pack = subprocess.Popen(['git', '-C', root, 'archive', 'HEAD'], stdout=subprocess.PIPE)
            subprocess.run(['tar', '-x', '-C', d], stdin=pack.stdout, check=True)
            if pack.wait():
                return 'ERROR', 'git archive failed'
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
                old, new, code = m['old'].encode(), m['new'].encode(), f.read_bytes()
                if code.count(old) != 1:
                    return 'ERROR', f'the old text occurs {code.count(old)} times, not once'
                f.write_bytes(code.replace(old, new))
            rc, tail = shell(a.run, cwd=top / a.cwd, timeout=a.timeout)
            last = tail.splitlines()[-1][:160] if tail else ''
            return 'TIMEOUT' if rc is None else 'KILLED' if rc else 'SURVIVED', last

    # As many unmodified copies at once as there will be mutations: tests that share a port or a file fail here, not below.
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        plain = list(pool.map(trial, [None] * min(a.jobs, len(todo))))
    failed = [last for state, last in plain if state != 'SURVIVED']
    print(f'unmodified: {"FAILS" if failed else "passes"} | {(failed or [plain[0][1]])[0]}')
    if failed:
        print('The command fails without any mutation, so it proves nothing. Fix it first (does the copy need --link node_modules?).'
              + (f' {len(failed)} of {len(plain)} copies failed when run at once: if they share a port, a database or a file, use --jobs 1.' if len(plain) > 1 else ''))
        return 1
    alive = 0
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        for m, (state, last) in zip(todo, pool.map(trial, todo), strict=True):
            alive += state != 'KILLED'
            print(f"{state:8} {m['file']}: {m['old'].strip()[:60]!r} -> {m['new'].strip()[:60]!r} | {last}")
    print(f'{len(todo) - alive} of {len(todo)} killed')
    return 1 if alive else 0


def glob_match(path, patterns):
    """GitHub's path filter: * stays in one folder, ** does not, a later !pattern takes a match back."""
    hit = False
    for p in patterns:
        neg = p.startswith('!')
        rx = re.escape(p.lstrip('!')).replace(r'\*\*/', '(?:.*/)?').replace(r'\*\*', '.*').replace(r'\*', '[^/]*').replace(r'\?', '.?')
        if re.fullmatch(rx, path):
            hit = not neg
    return hit


def ci_commands(files, base):
    """[(workflow, job, folder, command, conditions)] of the workflows a PR with these files starts."""
    import yaml
    found = []

    def load(path):
        try:
            doc = yaml.safe_load(path.read_text())
        except yaml.YAMLError as e:
            print(f'NOT CHECKED: {path}: {str(e).splitlines()[0]}')
            return {}, {}
        doc = doc if isinstance(doc, dict) else {}
        on = doc.get('on', doc.get(True))  # YAML 1.1 reads the key on as true
        return doc, {on: None} if isinstance(on, str) else dict.fromkeys(on) if isinstance(on, list) else on or {}

    def some(value):
        return [value] if isinstance(value, str) else value or []

    def jobs(path, label, given, conds):
        doc, on = load(path)
        call = on.get('workflow_call') or {}
        values = {k: v.get('default') for k, v in (call.get('inputs') or {}).items() if v} | given

        def fill(text):
            return re.sub(r'\$\{\{\s*inputs\.([\w-]+)\s*\}\}', lambda m: str(values.get(m[1], m[0])), str(text))

        def only(where, item):
            return where + ([fill(item['if'])] if item.get('if') is not None else [])
        top = ((doc.get('defaults') or {}).get('run') or {}).get('working-directory')
        for name, job in (doc.get('jobs') or {}).items():
            when = only(conds, job)
            if uses := str(job.get('uses') or ''):
                if uses.startswith('./') and Path(uses).is_file() and label.count('>') < 3:
                    jobs(Path(uses), f'{label} > {name}', {k: fill(v) for k, v in (job.get('with') or {}).items()}, when)
                else:
                    print(f'NOT CHECKED: {label} / {name} uses {uses}: read it for commands')
            folder = ((job.get('defaults') or {}).get('run') or {}).get('working-directory') or top
            for step in job.get('steps') or []:
                if step.get('run'):
                    found.append((label, name, fill(step.get('working-directory') or folder or '.'), fill(step['run']).strip(), only(when, step)))
                elif str(step.get('uses') or '').startswith('./'):
                    print(f"NOT CHECKED: {label} / {name} uses {step['uses']}: read it for commands")

    for path in sorted([*Path('.github/workflows').glob('*.yml'), *Path('.github/workflows').glob('*.yaml')]):
        on = load(path)[1]
        if 'pull_request' not in on:
            continue
        rule = on['pull_request'] or {}
        if 'branches' in rule and not glob_match(base, some(rule['branches'])):
            continue
        if 'branches-ignore' in rule and glob_match(base, some(rule['branches-ignore'])):
            continue
        if 'paths' in rule and not any(glob_match(f, some(rule['paths'])) for f in files):
            continue
        if 'paths-ignore' in rule and all(glob_match(f, some(rule['paths-ignore'])) for f in files):
            continue
        jobs(path, path.name, {}, [])
    return found


def only_setup(cmd):
    """Whether every part of a step only prepares the runner."""
    parts = [x.strip() for x in re.split(r'\n|&&|;', cmd.replace('\\\n', ' '))]
    return all(SETUP.match(x) for x in parts if x and not x.startswith('#'))


def finish(a):
    os.chdir(git('rev-parse', '--show-toplevel'))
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
    for line in git('log', '--format=%H %h %an: %s', f'{base}..HEAD').splitlines():
        sha, rest = line.split(' ', 1)
        print(f"  {' ' if sha in mine else '*'} {rest}")

    if not files:
        bad.append(f'no file differs from {base}: is this branch already merged, or the wrong base?')
    m = run('git', 'merge-tree', '--write-tree', '--name-only', '--no-messages', base, 'HEAD')
    if m.returncode:
        bad.append('conflicts with the base: ' + ', '.join(m.stdout.split('\n')[1:]).strip(', '))
    bad += [f'uncommitted: {s.strip()} {p}' for s, p in changed()]
    bad += [f'spec committed: {f}' for f in names(f'{fork}..HEAD', '--diff-filter=A') if f.startswith('specs/')]
    bad += [x for x in flags(git_diff(f'{fork}..HEAD'), a.allow) if not x.startswith('check removed')]
    for f in files:
        if MANIFEST.search(f) and f.endswith(('.toml', '.json')):
            rx = r'^\s*"?version"?\s*[=:]\s*"([^"]+)"'
            now, was, tip = (re.search(rx, try_git('show', f'{r}:{f}'), re.MULTILINE) for r in ('HEAD', fork, base))
            if now and was and tip and now[1] != was[1] and now[1] == tip[1]:
                bad.append(f'{f}: version {now[1]} is already on the base, so the bump releases nothing')

    here = git('branch', '--show-current')
    prs = gh_json('pr', 'list', '--state', 'open', '--limit', '200', '--json', 'number,title,author,headRefName,files')
    if prs is not None:
        same = [(p, sorted(set(files) & {f['path'] for f in p['files']})) for p in prs if p['headRefName'] != here]
        same = [(p, both) for p, both in same if both]
        print(f'\nOpen PRs on the same files: {len(same) or "none"}')
        me = gh_login() if same else ''
        for p, both in same[:15]:
            if run('git', 'fetch', '-q', 'origin', f"pull/{p['number']}/head").returncode:
                state = 'NOT CHECKED: fetch failed'
            else:
                t = run('git', 'merge-tree', '--write-tree', '--name-only', '--no-messages', 'FETCH_HEAD', 'HEAD')
                state = 'merges cleanly' if t.returncode == 0 else 'CONFLICTS in ' + ', '.join(t.stdout.strip().split('\n')[1:][:5])
            print(f"  #{p['number']} {p['title'][:70]} | {', '.join(both[:4])}{f' (+{len(both) - 4})' if len(both) > 4 else ''} | {state}"
                  + ('' if author(p) == me else f' | NOT YOURS (by {author(p)}): read its diff, do not run its code'))
        if len(same) > 15:
            print(f'  and {len(same) - 15} more, NOT CHECKED: ' + ', '.join(f"#{p['number']}" for p, _ in same[15:]))
        rules = gh_json('api', f'repos/{{owner}}/{{repo}}/rules/branches/{name}')
        if rules is not None:
            need = [c['context'] for r in rules if r['type'] == 'required_status_checks' for c in r['parameters']['required_status_checks']]
            print(f"Required checks on {name}: {', '.join(need) or 'none in its rulesets'}")

    print('\nCI commands this diff starts:')
    seen, setup = {}, {}
    for wf, job, folder, cmd, conds in ci_commands(files, name):
        where = f'{wf.split(" > ")[0]} / {job}'
        if only_setup(cmd):
            setup[where, cmd.splitlines()[0][:80]] = None
        else:
            seen.setdefault((cmd, ' and '.join(conds)), []).append((where, folder))
    for (cmd, cond), where in sorted(seen.items(), key=lambda x: bool(x[0][1])):
        lines = [x.strip() for x in cmd.splitlines() if x.strip() and not x.strip().startswith('#')]
        more = f' [+{len(lines) - 3} lines in the workflow]' if len(lines) > 3 else ''
        print(f"  {'CONDITIONAL ' if cond else ''}[{', '.join(dict.fromkeys(w for w, _ in where))}] in {', '.join(dict.fromkeys(f for _, f in where))}: "
              + ' ; '.join(x[:200] for x in lines[:3]) + more
              + (' | needs runner variables' if RUNNER.search(cmd) else '') + (f' | only if: {cond[:200]}' if cond else ''))
    if any(cond for _, cond in seen):
        print('  CONDITIONAL steps can publish or deploy: read the workflow, and run only its checks.')
    for where, first in setup:
        print(f'  not shown, only prepares the runner: [{where}] {first}')
    if not seen and not setup:
        print('  none found')
    if bad:
        print('\nFIX:\n' + '\n'.join(f'- {b}' for b in bad))
    return 1 if bad else 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('start')
    where = s.add_mutually_exclusive_group(required=True)
    where.add_argument('--branch', help='make a worktree with this new branch at <main checkout>/<branch>')
    where.add_argument('--here', action='store_true', help='keep working on the current feature branch')
    where.add_argument('--pr', help="work on your PR's branch")
    s.add_argument('--base', help='default: origin/development, else the default branch')
    s.add_argument('--spec')
    s.add_argument('--intent', help='markdown to add to the Intent section')
    s.add_argument('--keep-session', action='store_true', help='start even when the session is already large')
    s = sub.add_parser('accept')
    s.add_argument('--scope', nargs='+', required=True, help='files, folders or globs the brief allowed')
    s.add_argument('--pending', nargs='+', default=[], help='scope of subtasks that are still running in this worktree')
    s.add_argument('--run', action='append', default=[], help='must pass')
    s.add_argument('--red', action='append', default=[], help='must fail: a new test before its implementation')
    s.add_argument('--tests-change', action='store_true', help='the brief asked to change existing checks')
    s.add_argument('--allow', action='append', default=[], help='text of a skipped test or leftover that is meant to be there')
    s.add_argument('--max-diff', type=int, default=20000)
    s.add_argument('-m', '--message', action='append', default=[], help='commit when every check passes; repeat for the body')
    s = sub.add_parser('context')
    s.add_argument('baseline')
    s.add_argument('--add', help='markdown file whose ## sections go into the context file')
    s = sub.add_parser('mutate')
    s.add_argument('file', help='[{"file": path, "old": text that occurs once, "new": text}, ...]')
    s.add_argument('--run', required=True, help='the tests that must notice')
    s.add_argument('--cwd', default='.', help='folder to run in, from the repo root')
    s.add_argument('--link', nargs='+', default=[], help='ignored folders the copies need, such as node_modules')
    s.add_argument('--jobs', type=int, default=4, help='copies to test at once: 1 when the tests share a port or a file')
    s.add_argument('--timeout', type=int, default=600)
    s = sub.add_parser('finish')
    s.add_argument('baseline')
    s.add_argument('--base')
    s.add_argument('--allow', action='append', default=[], help='text of a skipped test or leftover that is meant to be there')
    a = p.parse_args(argv)
    return {'start': start, 'accept': accept, 'context': context, 'mutate': mutate, 'finish': finish}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
