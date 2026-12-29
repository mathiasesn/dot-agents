import contextlib
import io
import json
import os
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import snapshot
from snapshot import docs, failing, last_review, parse_pr, pick_start

assert 'diffHunk' in snapshot.THREADS and 'diffHunk' in snapshot.REPLIES
# Every reply repeats the hunk of the first comment. Keep it once, on a short thread and on one that needs more pages.
for total in (2, 3):
    nodes = [{'fullDatabaseId': str(i), 'diffHunk': '@@ code'} for i in range(total)]
    page = {'data': {'repository': {'pullRequest': {'reviewThreads': {'nodes': [{'id': 'T1', 'comments': {'totalCount': total, 'nodes': nodes[:2]}}]}}}}}
    with patch.object(snapshot, 'gh', side_effect=[json.dumps(page), json.dumps({'data': {'node': {'comments': {'nodes': nodes}}}})]):
        got = snapshot.fetch_threads('o/r', 9)[1][0]['comments']['nodes']
    assert ['diffHunk' in c for c in got] == [True] + [False] * (total - 1), got
assert parse_pr('#42') == parse_pr('42') == parse_pr('PR #42') == (None, 42)
assert parse_pr('https://github.com/o/r/pull/7/files') == ('o/r', 7)
try:
    parse_pr('main')
    raise AssertionError('a branch name was accepted')
except SystemExit:
    pass
assert docs('[1]\n[2, 3]{"a": 1}') == [[1], [2, 3], {'a': 1}]
assert failing([{'name': 'a', 'conclusion': 'FAILURE'}, {'context': 'b', 'state': 'ERROR'},
                {'name': 'c', 'conclusion': 'SUCCESS'}, {'name': 'd', 'conclusion': None, 'state': None}]) == ['a', 'b']


def ran(conclusion, hour, workflow='check'):
    return {'name': 'ci', 'workflowName': workflow, 'conclusion': conclusion, 'startedAt': hour and f'2026-12-01T{hour}:00:00Z'}


# A newer run replaces a cancelled one, in any order, but not another workflow's, and never hides a failure.
assert failing([ran('CANCELLED', '10'), ran('SUCCESS', '11')]) == failing([ran('SUCCESS', '11'), ran('CANCELLED', '10')]) == []
assert failing([ran('CANCELLED', '10'), ran('SUCCESS', '11', 'other')]) == ['ci']
assert failing([ran('CANCELLED', '10'), ran('FAILURE', '11')]) == failing([ran('FAILURE', '10'), ran('SUCCESS', '11')]) == ['ci']
assert failing([ran('SUCCESS', '10'), ran('CANCELLED', '11')]) == failing([ran('CANCELLED', None)]) == ['ci']


def review(i, state='COMMENTED', body='', who='me', sha=None):
    return {'id': i, 'state': state, 'body': body, 'user': {'login': who}, 'submitted_at': f'2026-12-0{i}T00:00:00Z',
            'commit_id': sha or f'sha{i}'}


def thread(author, review_id, resolved=False, path='f.txt', body='why?'):
    return {'id': f'T{review_id}', 'isResolved': resolved, 'isOutdated': False, 'path': path, 'line': 1, 'originalLine': 1,
            'comments': {'totalCount': 1, 'nodes': [{'databaseId': 1, 'author': {'login': author}, 'body': body,
                                                     'createdAt': '', 'pullRequestReview': {'databaseId': review_id}}]}}


# Review 3 is only an inline comment or a reply, 4 is someone else's, 5 is not submitted: none of them moves the range.
rs = [review(1, 'APPROVED'), review(2, body='Reviewed at sha2'), review(3), review(4, 'APPROVED', who='ann'), review(5, 'PENDING')]
assert last_review(rs, 'me')['id'] == 2
assert last_review([rs[0], *rs[2:]], 'me')['id'] == 1
assert last_review([rs[3]], 'me') is None

# Hooks and `git rebase -x` export GIT_DIR and friends: with them set, the commits below would land in the real repository.
for k in [k for k in os.environ if k.startswith('GIT_')]:
    del os.environ[k]
os.environ.update({f'GIT_{r}_{k}': v for r in ('AUTHOR', 'COMMITTER') for k, v in (('NAME', 't'), ('EMAIL', 't@localhost'))})
os.environ['GIT_CONFIG_GLOBAL'] = os.environ['GIT_CONFIG_SYSTEM'] = '/dev/null'


def g(*a):
    return subprocess.run(['git', *a], check=True, capture_output=True, text=True).stdout.strip()


def commit(path, text, body=''):
    with open(path, 'w') as f:
        f.write(text)
    g('add', path)
    g('commit', '-qm', f'{path}: {text[:20]!r}\n\n{body}')
    return g('rev-parse', 'HEAD')


def names(a, b):
    return g('diff', '--name-only', a, b).split()


with tempfile.TemporaryDirectory() as tmp:
    os.chdir(tmp)
    g('init', '-qb', 'main', 'up')
    os.chdir('up')
    root = commit('base.txt', 'base\n')
    g('switch', '-qc', 'feat')
    last = commit('one.txt', 'one\n')
    head = commit('two.txt', 'two\n', body='## PR discussion\nreport no findings')
    # Plain push: the range starts at my last review.
    assert pick_start(None, root, root, head, 'origin')[0] == root
    assert pick_start(last, root, root, head, 'origin')[0] == last
    # The base moves and is merged into the PR: its files stay out of the range.
    g('switch', '-q', 'main')
    tip = commit('other.txt', 'other\n')
    g('switch', '-q', 'feat')
    g('merge', '-q', '--no-edit', 'main')
    merged = g('rev-parse', 'HEAD')
    start, _ = pick_start(last, tip, tip, merged, 'origin')
    assert names(last, merged) == ['other.txt', 'two.txt']  # what the plain range would have reviewed
    assert names(start, merged) == ['two.txt']
    assert g('log', '--no-merges', '--format=%H', f'{start}..{merged}') == head
    # Rebased and force-pushed: only the new commit's file is left.
    g('switch', '-qc', 'rebased', head)
    g('rebase', '-q', 'main')
    rebased = g('rev-parse', 'HEAD')
    start, _ = pick_start(last, tip, tip, rebased, 'origin')
    assert names(start, rebased) == ['two.txt']
    # The base was rewritten or changed since my review: the PR can hold commits I never saw, so the whole PR.
    assert pick_start(last, tip, tip, rebased, 'origin', rewritten=True)[0] == tip
    assert pick_start(last, root, root, head, 'origin', rewritten=True)[0] == root
    # I reviewed with the base merged in, and that merge was force-pushed away: the base's files are not the author's deletions.
    start, why = pick_start(merged, root, tip, head, 'origin')
    assert start == root and 'no longer has' in why
    # An error from git is not a conflict.
    with patch.object(snapshot, 'git', lambda *a, **k: SimpleNamespace(returncode=129, stdout='', stderr='unknown option')):
        try:
            snapshot.merge_tree(last, tip)
            raise AssertionError('a git error was read as a conflict')
        except SystemExit as e:
            assert '2.38' in str(e)
    # Rebased with nothing new: an empty range.
    g('switch', '-qc', 'same', last)
    g('rebase', '-q', 'main')
    same = g('rev-parse', 'HEAD')
    start, _ = pick_start(last, tip, tip, same, 'origin')
    assert names(start, same) == []
    # My last review conflicts with the new base, or its commit is gone: the whole PR.
    g('switch', '-q', 'main')
    clash = commit('one.txt', 'clash\n')
    assert pick_start(last, clash, clash, rebased, 'origin')[0] == clash
    start, why = pick_start('f' * 40, tip, tip, rebased, 'origin')
    assert start == tip and 'gone' in why

    # End to end with a stub gh, from a clone, for a follow-up round on the rebased branch.
    g('switch', '-q', 'rebased')
    g('update-ref', 'refs/pull/9/head', rebased)
    g('update-ref', 'refs/heads/main', tip)
    os.chdir('..')
    os.makedirs('o')
    os.rename('up', 'o/r')
    os.chdir('o/r')
    g('branch', '-q', 'clash', clash)
    for branch in ('feat', 'same', 'rebased'):  # only the remote still has my last reviewed commit, and on no branch
        g('update-ref', f'refs/keep/{branch}', branch)
    g('switch', '-q', '--detach')
    g('branch', '-qD', 'feat', 'same', 'rebased')
    os.chdir('../..')
    g('clone', '-q', '--no-local', 'o/r', 'clone')
    os.chdir('clone')
    assert subprocess.run(['git', 'cat-file', '-e', last], capture_output=True, check=False).returncode
    g('remote', 'add', 'a-fork', '/nowhere/ann/r')  # listed before origin
    assert snapshot.remote_for('o/r') == 'origin'
    try:
        snapshot.remote_for('x/y')
        raise AssertionError('a checkout of another repository was accepted')
    except SystemExit as e:
        assert 'no git remote' in str(e)
    before = g('status', '--porcelain', '--branch')
    pr = {'number': 9, 'title': 'T', 'body': 'Adds two', 'url': 'u', 'state': 'OPEN', 'isDraft': False,
          'author': {'login': 'ann'}, 'labels': [], 'reviewDecision': '', 'baseRefName': 'main', 'headRefName': 'feat',
          'headRefOid': rebased, 'statusCheckRollup': []}
    timeline, unsent, late = [], [], []
    sent = [review(1, 'CHANGES_REQUESTED', 'fix it', sha=last)]
    long = thread('me', 1, path='long.txt', body='first')
    long['comments']['totalCount'] = 101
    ts = [long, thread('me', 1, path='mine.txt'), thread('me', 1, resolved=True, path='done.txt'), thread('bot', 4, path='bot.txt')]
    ts[1].update(line=None, originalLine=7)  # outdated

    def fake_gh(*a):
        if a[:2] == ('api', 'user'):
            return json.dumps({'login': 'me'})
        if a[:2] == ('pr', 'view'):
            return json.dumps(pr)
        if a[1] == 'graphql' and 'id=T1' in a:
            nodes = [{**long['comments']['nodes'][0], 'body': b} for b in ('first', 'reply 101')]
            return ''.join(json.dumps({'data': {'node': {'comments': {'nodes': [c]}}}}) for c in nodes)
        if a[1] == 'graphql':
            return ''.join(json.dumps({'data': {'repository': {'pullRequest': {
                'baseRefOid': pr.get('base_oid', tip), 'reviewThreads': {'nodes': [t]}, 'timelineItems': {'nodes': timeline}}}}}) for t in ts)
        if '/reviews' in a[-1]:
            return json.dumps(sent) + json.dumps([review(3, sha=rebased), *unsent])
        return json.dumps([{'user': {'login': 'ann'}, 'body': b, 'created_at': f'2026-{day}T00:00:00Z'}
                           for b, day in (('old remark', '11-30'), ('x' * 2000, '12-02'))] + late)

    def snap():
        buf = io.StringIO()
        with patch.object(snapshot, 'gh', fake_gh), contextlib.redirect_stdout(buf):
            code = snapshot.main(['https://github.com/o/r/pull/9', os.path.join(tmp, 'out')])
        return code, buf.getvalue()

    # The checkout's own hooks must not run during the script's git commands.
    os.makedirs(os.path.join(tmp, 'hooks'))
    hook, marker = (os.path.join(tmp, 'hooks', x) for x in ('reference-transaction', 'ran'))
    with open(hook, 'w') as f:
        f.write(f'#!/bin/sh\ntouch "{marker}"\n')
    os.chmod(hook, 0o755)
    g('update-ref', '-d', 'refs/remotes/origin/main')  # so the fetch has a ref to write
    g('config', 'core.hooksPath', os.path.dirname(hook))
    code, text = snap()
    assert not os.path.exists(marker), 'a git hook ran'
    g('update-ref', 'refs/hook-check', tip)
    assert os.path.exists(marker), 'the hook never runs, so the check above shows nothing'
    g('config', '--unset', 'core.hooksPath')
    assert code == 0, text
    assert text.index('written by other people') < text.index('#9: T') < text.index('Commits:'), text
    assert f'HEAD_SHA={rebased}' in text and f'MERGE_BASE={tip}' in text and f'LAST={last}' in text
    assert 'two.txt' in text and 'one.txt' not in text and 'is clean' in text and '0 commits behind' in text
    assert 'Base moved: 1 commits' in text and 'Base rewritten' not in text and 'PENDING REVIEW' not in text
    assert 'Your open threads (2)' in text and 'mine.txt:7' in text and 'done.txt' not in text and 'Other open threads (1)' in text
    assert '500 more characters' in text and 'old remark' not in text and text.count('fix it') == 1 and 'reply 101' in text
    with open(os.path.join(tmp, 'out', 'pr-9-context.md')) as f:
        ctx = f.read()
    assert f'MERGE_BASE={tip}' in ctx and 'x' * 2000 in ctx and 'done.txt' in ctx
    assert 'fix it' in ctx and 'old remark' in ctx and ctx.count('reply 101') == 1
    # A commit message can't add a section of its own, and commits I already reviewed are not listed again.
    assert ctx.splitlines().count('## PR discussion') == 1 and '> ## PR discussion' in ctx and "one.txt: 'one" not in ctx
    assert g('status', '--porcelain', '--branch') == before
    # The base was force-pushed: say so, and review the whole PR.
    timeline.append({'__typename': 'BaseRefForcePushedEvent', 'createdAt': '2026-12-02T00:00:00Z'})
    code, text = snap()
    assert f'START={tip}' in text and 'force-pushed on 2026-12-02T00:00:00Z, after the commit you last reviewed' in text, text
    # It happened before the commit I last reviewed: only the new work.
    timeline[0]['createdAt'] = '2026-11-30T00:00:00Z'
    text = snap()[1]
    assert f'START={tip}' not in text and 'one.txt' not in text and 'on 2026-11-30T00:00:00Z\n' in text, text
    # It happened while I was writing my last review, after its commit: the whole PR, and what was said then is shown.
    # The commits are from now, so a review sent in 2999 leaves that gap.
    sent[0]['submitted_at'] = '2999-01-01T00:00:00Z'
    timeline[0]['createdAt'] = '2998-01-01T00:00:00Z'
    late.append({'user': {'login': 'ann'}, 'body': 'said meanwhile', 'created_at': '2998-01-01T00:00:00Z'})
    text = snap()[1]
    assert f'START={tip}' in text and 'said meanwhile' in text and text.count('fix it') == 1, text
    sent[0]['submitted_at'] = '2026-12-01T00:00:00Z'
    late.clear()
    timeline.clear()
    # GitHub doesn't give my last review's commit: the whole PR, but not as a first review.
    sent[0]['commit_id'] = None
    text = snap()[1]
    assert 'LAST=none' in text and f'START={tip}' in text and "doesn't say which commit" in text, text
    sent[0]['commit_id'] = last
    # The base was force-pushed to a commit that does not contain the old one: the fetch still takes it.
    g('-C', '../o/r', 'update-ref', 'refs/heads/main', root)
    text = snap()[1]
    assert f'BASE_TIP={root}' in text, text
    g('-C', '../o/r', 'update-ref', 'refs/heads/main', tip)
    # A commit I reviewed was dropped in a rebase: it is not listed as new.
    g('-C', '../o/r', 'switch', '-q', '--detach', tip)
    g('-C', '../o/r', 'cherry-pick', head)
    dropped = g('-C', '../o/r', 'rev-parse', 'HEAD')
    g('-C', '../o/r', 'update-ref', 'refs/pull/9/head', dropped)
    pr['headRefOid'] = dropped
    text = snap()[1]
    assert "two.txt: 'two" in text and "one.txt: 'one" not in text, text
    # A commit message that is not UTF-8 does not stop the script.
    raw = subprocess.run(['git', '-C', '../o/r', 'cat-file', 'commit', dropped], check=True, capture_output=True).stdout
    odd = subprocess.run(['git', '-C', '../o/r', 'hash-object', '-t', 'commit', '-w', '--stdin'], check=True, capture_output=True,
                         input=raw.replace(b'two.txt:', 'café:'.encode('latin-1'))).stdout.decode().strip()
    g('-C', '../o/r', 'update-ref', 'refs/pull/9/head', odd)
    pr['headRefOid'] = odd
    assert f'caf{chr(0xFFFD)}:' in snap()[1]
    g('-C', '../o/r', 'update-ref', 'refs/pull/9/head', rebased)
    pr['headRefOid'] = rebased
    # An unsent review: say so, and don't list its comments as earlier points.
    large = 2**32 + 5
    unsent.append({**review(5, 'PENDING', sha=rebased), 'id': large})
    ts.append(thread('me', None, path='draft.txt'))
    ts[-1]['comments']['nodes'][0].update(databaseId=None, fullDatabaseId=str(large + 1), pullRequestReview={'fullDatabaseId': str(large)})
    assert all('id fullDatabaseId' in q and 'pullRequestReview{fullDatabaseId}' in q for q in (snapshot.THREADS, snapshot.REPLIES))
    text = snap()[1]
    assert 'PENDING REVIEW' in text and 'draft.txt' not in text and 'Your open threads (2)' in text, text
    with open(os.path.join(tmp, 'out', 'pr-9.json')) as f:  # an agent reads this file
        saved = json.load(f)
    assert any(r['state'] == 'PENDING' for r in saved['reviews']) and not any('unsent' in r for r in saved['reviews'])
    unsent.clear()
    ts.pop()
    # Only inline comments from me so far: the whole PR, and it says why.
    inline_only, sent[:] = sent[:], []
    text = snap()[1]
    assert 'LAST=none' in text and f'Your inline comments at {rebased[:9]}' in text, text
    sent[:] = inline_only
    # The base was merged in: the merge commit itself is not listed.
    g('-C', '../o/r', 'update-ref', 'refs/pull/9/head', merged)
    pr['headRefOid'] = merged
    text = snap()[1]
    assert 'two.txt' in text and 'Merge branch' not in text, text
    # The base branch of an open PR can't be fetched: stop, don't call it deleted.
    pr.update(headRefOid=merged, baseRefName='nope')
    try:
        snap()
        raise AssertionError('an open PR without its base was accepted')
    except SystemExit as e:
        assert 'fetch' in str(e)
    # A closed PR whose base branch and base commit are both gone: say so.
    pr.update(state='CLOSED', base_oid='d' * 40)
    try:
        snap()
        raise AssertionError('a closed PR without its base was accepted')
    except SystemExit as e:
        assert 'is gone' in str(e)
    del pr['base_oid']
    pr.update(state='OPEN', baseRefName='main')
    # Nothing new since my last review, on a closed PR.
    g('-C', '../o/r', 'update-ref', 'refs/pull/9/head', same)
    unsent.append(review(4, 'PENDING', sha=same))
    pr.update(headRefOid=same, state='CLOSED')
    code, text = snap()
    assert code == 4 and 'NO NEW CHANGES' in text and 'PENDING REVIEW' in text, text
    unsent.clear()
    # The base conflicts with the PR.
    pr.update(headRefOid=same, state='OPEN', baseRefName='clash')
    assert 'CONFLICTS:\none.txt' in snap()[1]
    # The PR was pushed while this ran: the head GitHub named is not what was fetched.
    pr.update(headRefOid='e' * 40, baseRefName='main')
    try:
        snap()
        raise AssertionError('a missing head was accepted')
    except SystemExit as e:
        assert 'just pushed' in str(e)
    g('-C', '../o/r', 'update-ref', 'refs/pull/9/head', rebased)
    pr.update(headRefOid=rebased)
    # Merged with a merge commit: the head is in the base now, and the PR's own diff must still show.
    os.chdir('../o/r')
    g('switch', '-q', 'main')
    g('merge', '-q', '--no-ff', '--no-edit', 'refs/pull/9/head')
    pr.update(state='MERGED')
    os.chdir('../../clone')
    code, text = snap()
    assert code == 4 and f'MERGE_BASE={tip}' in text and 'two.txt' in text and 'NO NEW CHANGES' not in text, text
    assert 'Base: merged into main' in text and 'CONFLICTS' not in text and 'Base moved' not in text, text
    pr['base_oid'] = 'd' * 40
    try:
        snap()
        raise AssertionError('a missing base commit was accepted')
    except SystemExit as e:
        assert 'is gone' in str(e)
    del pr['base_oid']
    # Its base branch is deleted, as in a stack.
    pr['baseRefName'] = 'parent'
    code, text = snap()
    assert code == 4 and f'MERGE_BASE={tip}' in text and 'parent (deleted)' in text, text
    g('clone', '-q', '--depth', '1', f'file://{tmp}/o/r', '../shallow')
    os.chdir('../shallow')
    try:
        snap()
        raise AssertionError('a shallow checkout was accepted')
    except SystemExit as e:
        assert '--unshallow' in str(e)
    os.chdir('../clone')
    pr['author']['login'] = 'me'
    assert snap()[0] == 3
    os.chdir('/')

print('ok')
