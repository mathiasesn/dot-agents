import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import round as rnd

os.environ.update({f'GIT_{r}_{k}': v for r in ('AUTHOR', 'COMMITTER') for k, v in (('NAME', 't'), ('EMAIL', 't@localhost'))})
os.environ['GIT_CONFIG_GLOBAL'] = os.environ['GIT_CONFIG_SYSTEM'] = '/dev/null'
real_run = subprocess.run


def g(*a):
    return real_run(['git', *a], check=True, capture_output=True, text=True).stdout.strip()


def commit(path, text):
    with open(path, 'w') as f:
        f.write(text)
    g('add', path)
    g('commit', '-qm', path)
    return g('rev-parse', 'HEAD')


def exits(fn, *a):
    try:
        fn(*a)
    except SystemExit as e:
        return str(e)
    raise AssertionError('did not stop')


assert rnd.parse_draft('=== reply T1\nyes\n\n=== summary\nDone\n') == ({'T1': 'yes'}, {'summary': 'Done'})
assert 'missing' in exits(rnd.parse_draft, '=== reply T1\nyes\n')
assert 'empty' in exits(rnd.parse_draft, '=== reply T1\n\n=== summary\nDone')
assert 'twice' in exits(rnd.parse_draft, '=== reply T1\na\n=== reply T1\nb\n=== summary\nDone')
assert 'every line' in exits(rnd.parse_draft, 'stray\n=== summary\nDone')


def rev(i, who, state, body='', at=None):
    return {'id': i, 'node_id': f'R{i}', 'html_url': f'url{i}', 'user': {'login': who, 'type': 'User'}, 'state': state, 'body': body,
            'commit_id': 'x', 'submitted_at': at or f'2026-12-{i:02}T00:00:00Z'}


# A comment leaves an approval standing; a later change request does not.
assert rnd.standing([rev(1, 'ann', 'APPROVED'), rev(2, 'ann', 'COMMENTED'), rev(3, 'bo', 'APPROVED'),
                     rev(4, 'bo', 'CHANGES_REQUESTED'), rev(5, 'me', 'COMMENTED')], 'me') == {'ann': 'APPROVED', 'bo': 'CHANGES_REQUESTED'}


# Only people with write access can start a push without a yes. A role GitHub left out counts as outside.
assert rnd.outsiders([{'comments': {'nodes': [{'author': {'login': 'ann'}, 'authorAssociation': 'MEMBER'}, {'author': None, 'authorAssociation': 'NONE'}]}}],
                     [{'user': {'login': 'eve'}, 'author_association': 'CONTRIBUTOR'}, {'user': {'login': 'me'}, 'author_association': 'NONE'}],
                     [{'user': {'login': 'bo'}}], 'me') == {'ghost': 'NONE', 'eve': 'CONTRIBUTOR', 'bo': 'unknown'}


def say(i, who, body):
    return {'databaseId': i, 'author': {'login': who}, 'body': body, 'createdAt': '2026-12-05T00:00:00Z',
            'diffHunk': '@@ -1 +1 @@\n+old hunk line', 'pullRequestReview': {'databaseId': 1}}


def thread(tid, comments, resolved=False, path='f.txt', line=2):
    return {'id': tid, 'isResolved': resolved, 'isOutdated': line is None, 'path': path, 'line': line, 'originalLine': 2,
            'comments': {'totalCount': len(comments), 'nodes': comments}}


with tempfile.TemporaryDirectory() as tmp:
    os.chdir(tmp)
    os.makedirs('o')
    g('init', '-qb', 'main', 'o/r')
    os.chdir('o/r')
    commit('base.txt', 'base\n')
    g('switch', '-qc', 'fix/a')
    first = commit('f.txt', 'one\ntwo\nthree\n')
    os.chdir('../..')
    g('clone', '-q', '-b', 'fix/a', 'o/r', 'clone')
    head = (os.chdir('o/r'), commit('g.txt', 'pushed from elsewhere\n'))[1]
    g('update-ref', 'refs/pull/7/head', head)
    os.chdir('../../clone')

    pr = {'number': 7, 'id': 'PR7', 'title': 'T', 'body': 'Body', 'url': 'u', 'state': 'OPEN', 'isDraft': False, 'author': {'login': 'me'},
          'labels': [], 'reviewDecision': '', 'baseRefName': 'main', 'headRefName': 'fix/a', 'headRefOid': head,
          'statusCheckRollup': [{'name': 'ci', 'conclusion': 'SUCCESS', 'status': 'COMPLETED'}], 'mergeable': 'MERGEABLE',
          'reviewRequests': [], 'isCrossRepository': False}
    threads = [thread('T1', [say(1, 'ann', 'crash on two')]), thread('T2', [say(2, 'ann', 'why?'), say(3, 'me', 'because')]),
               thread('T3', [say(4, 'ann', 'settled')], resolved=True), thread('T4', [say(5, 'bot', 'moved')], line=None),
               thread('T5', [say(6, 'ann', 'elsewhere')], path='base.txt', line=1)]
    reviews = [rev(1, 'ann', 'COMMENTED', 'old point'), rev(2, 'me', 'COMMENTED', 'Round 1 done'), rev(3, 'ann', 'CHANGES_REQUESTED', 'new nit')]
    comments = [{'id': 9, 'user': {'login': 'gate[bot]', 'type': 'Bot'}, 'body': 'v1', 'created_at': '2026-12-01T00:00:00Z',
                 'updated_at': '2026-12-01T00:00:00Z'}]
    writes, fail_on = [], []

    def fake_gh(*a):
        if a[:2] == ('api', 'user'):
            return json.dumps({'login': 'me'})
        if a[:2] == ('pr', 'view'):
            return json.dumps(pr)
        if a[1] == 'graphql':
            return json.dumps({'data': {'repository': {'pullRequest': {'baseRefOid': '', 'reviewThreads': {'nodes': threads},
                                                                       'timelineItems': {'nodes': []}}}}})
        return json.dumps(reviews if '/reviews' in a[-1] else comments)

    def fake_run(cmd, **kw):
        """GitHub's write side: keeps state, so a second run sees what the first one did."""
        if cmd[0] != 'gh':
            return real_run(cmd, **kw)
        sent = json.loads(kw['input'])
        if 'PATCH' in cmd:
            writes.append('description')
            pr['body'] = sent['body'].replace('\n', '\r\n')
            return subprocess.CompletedProcess(cmd, 0, json.dumps({'body': pr['body']}), '')
        q, v = sent['query'], sent['variables']
        kind = next(k for k in ('ThreadReply', 'submit', 'addPullRequestReview') if k in q)
        if kind in fail_on:
            fail_on.remove(kind)
            return subprocess.CompletedProcess(cmd, 1, '', 'HTTP 502')
        writes.append(kind)
        if kind == 'addPullRequestReview':
            reviews.append(rev(20, 'me', 'PENDING'))
            return subprocess.CompletedProcess(cmd, 0, json.dumps({'data': {kind: {'pullRequestReview': {'id': 'R20'}}}}), '')
        if kind == 'ThreadReply':
            next(t for t in threads if t['id'] == v['t'])['comments']['nodes'].append(say(50, 'me', v['b']))
            return subprocess.CompletedProcess(cmd, 0, '{"data": {}}', '')
        reviews[-1].update(state='COMMENTED', body=v['b'])
        if 'lost answer' in fail_on:
            fail_on.remove('lost answer')
            return subprocess.CompletedProcess(cmd, 1, '', 'timeout')
        return subprocess.CompletedProcess(cmd, 0, json.dumps({'data': {'submitPullRequestReview': {'pullRequestReview': {'url': 'url20'}}}}), '')

    log = os.path.join(tmp, 'log.jsonl')

    def go(*argv):
        buf = io.StringIO()
        with (patch.object(rnd.snapshot, 'gh', fake_gh), patch.object(rnd.subprocess, 'run', fake_run), patch.object(rnd, 'LOG', log),
              patch.object(rnd, 'GUARD', guard), patch.object(rnd.time, 'sleep', lambda _: None), contextlib.redirect_stdout(buf)):
            code = rnd.main(list(argv))
        return code, buf.getvalue()

    guard = os.path.join(tmp, 'guard.py')
    with open(guard, 'w') as f:
        f.write("import sys\nbad = 'proven' in open(sys.argv[2]).read()\nprint('- banned word' if bad else 'clean')\nsys.exit(bad)\n")
    dest, url = os.path.join(tmp, 'out'), 'https://github.com/o/r/pull/7'
    state = os.path.join(dest, 'pr-7.json')

    # Wrong branch, or uncommitted work: stop, and touch nothing.
    g('switch', '-qc', 'other')
    assert go('gather', url, dest)[0] == 5
    g('switch', '-q', 'fix/a')
    with open('f.txt', 'a') as f:
        f.write('mine\n')
    code, text = go('gather', url, dest)
    assert code == 5 and 'f.txt' in text and g('rev-parse', 'HEAD') == first
    g('checkout', '-q', 'f.txt')

    ctx = os.path.join('.git', 'review-context', 'fix-a.md')
    os.makedirs(os.path.dirname(ctx))
    with open(ctx, 'w') as f:
        f.write('## Intent\n\nkeep me\n\n## PR discussion\n\nstale\n\n## Callers\n\nkeep me too\n')
    code, text = go('gather', url, dest)
    assert code == 0 and g('rev-parse', 'HEAD') == head, text  # fast-forwarded to the PR head
    assert f'START={head}' in text and 'Threads to answer (3)' in text and '2> two' in text and 'old hunk line' in text
    assert text.count("not in this PR's diff") == 1 and 'new nit' in text and 'old point' not in text and 'v1' not in text
    assert 'Outside commenters: @ann unknown' in text and '@gate unknown (bot)' in text
    assert 'waiting' in text and 'resolved' in text and '@ann CHANGES_REQUESTED' in text
    assert 'old point' in go('gather', url + '#pullrequestreview-1', dest)[1]  # the one the URL names is always shown
    with open(ctx) as f:
        kept = f.read()
    assert kept.count('keep me') == 2 and 'stale' not in kept and 'settled' in kept and kept.count('## PR discussion') == 1

    draft = os.path.join(tmp, 'draft.md')

    def write(text):
        with open(draft, 'w') as f:
            f.write(text)

    # The base is merged into the round: check lists the round's own commits, not the base's.
    g('switch', '-qc', 'base-work', first)
    commit('base-only.txt', 'x\n')
    g('switch', '-q', 'fix/a')
    g('merge', '-q', '--no-ff', '-m', 'merge base', 'base-work')
    fixed = commit('f.txt', 'one\nTWO\nthree\n')
    write('=== reply T1\nproven\n=== reply T9\nx\n=== summary\nDone')
    code, text = go('check', state, draft)
    assert code == 1 and 'T1: - banned word' in text and 'no such thread: T9' in text and 'no reply drafted for T4' in text
    good = '=== reply T1\nFixed\n=== reply T4\nGone\n=== reply T5\nLater\n=== summary\nDone in this push\n=== description\nNew body\n'
    write(good + '=== log\n{"title": "a", "decision": "applied"}\n')
    code, text = go('check', state, draft)
    assert code == 0 and 'f.txt' in text and 'merge base' in text and 'base-only' not in text, text
    # Someone writes after gather, or a bot edits its comment in place: the draft is out of date.
    comments[0].update(body='v2', updated_at='2026-12-09T00:00:00Z')
    code, text = go('check', state, draft)
    assert code == 1 and 'v2' in text
    # Not pushed yet: nothing is written.
    code, text = go('post', state, draft)
    assert code == 1 and 'push first' in text and not writes
    pr['headRefOid'] = fixed
    # A new comment in a thread I'm answering stops the post; the bot's edit is only a note by then.
    threads[0]['comments']['nodes'].append(say(7, 'ann', 'wait, also three'))
    code, text = go('post', state, draft)
    assert code == 1 and 'also three' in text and 'note: new since gather, @gate' in text and not writes
    threads[0]['comments']['nodes'].pop()
    # A pending review I wrote by hand is never submitted for me.
    reviews.append(rev(19, 'me', 'PENDING'))
    assert 'did not start' in go('post', state, draft)[1] and not writes
    reviews.pop()
    # Fails half way, then the answer to the submit is lost: re-running never posts anything twice.
    fail_on += ['submit']
    assert 'Run the same command again' in exits(go, 'post', state, draft)
    fail_on += ['lost answer']
    exits(go, 'post', state, draft)
    code, text = go('post', state, draft)
    assert code == 0 and 'url20' in text and 'MERGEABLE' in text, text
    assert writes == ['addPullRequestReview'] + ['ThreadReply'] * 3 + ['submit', 'description'], writes
    assert go('post', state, draft)[0] == 0 and len(writes) == 6
    with open(log) as f:
        rows = [json.loads(x) for x in f]
    assert len(rows) == 1 and rows[0]['mode'] == 'address' and rows[0]['target'] == 'PR #7' and rows[0]['repo'] == 'r'
    # The description was edited on GitHub since gather: don't overwrite it.
    go('gather', url, dest)
    pr['body'] = 'Edited by hand'
    write('=== summary\nDone\n=== description\nMine')
    assert 'description changed on GitHub' in go('check', state, draft)[1]
    # Local and PR head diverged, someone else's PR, a closed one.
    pr['headRefOid'] = first
    g('commit', '-q', '--amend', '-m', 'rewritten')
    pr['headRefOid'] = fixed
    code, text = go('gather', url, dest)
    assert code == 5 and 'diverged' in text
    pr['state'] = 'MERGED'
    assert go('gather', url, dest)[0] == 4
    pr['author']['login'] = 'ann'
    assert go('gather', url, dest)[0] == 3
    os.chdir('/')

print('ok')
