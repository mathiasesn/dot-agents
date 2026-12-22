import contextlib
import io
import json
import os
import subprocess
import tempfile
from unittest.mock import patch

import snapshot
from snapshot import docs, failing, last_review, parse_pr, pick_start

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


def review(i, state='COMMENTED', body='', who='me', sha=None):
    return {'id': i, 'state': state, 'body': body, 'user': {'login': who}, 'submitted_at': f'2026-12-0{i}T00:00:00Z',
            'commit_id': sha or f'sha{i}'}


def thread(author, review_id, resolved=False, path='f.txt', body='why?'):
    return {'id': f'T{review_id}', 'isResolved': resolved, 'isOutdated': False, 'path': path, 'line': 1, 'originalLine': 1,
            'comments': {'totalCount': 1, 'nodes': [{'databaseId': 1, 'author': {'login': author}, 'body': body,
                                                     'createdAt': '', 'pullRequestReview': {'databaseId': review_id}}]}}


# Review 3 is only a reply in a thread, 4 is someone else's, 5 is not submitted: none of them moves the range.
rs = [review(1, 'APPROVED'), review(2), review(3), review(4, 'APPROVED', who='ann'), review(5, 'PENDING')]
assert last_review(rs, [thread('me', 2)], 'me')['id'] == 2
assert last_review(rs, [], 'me')['id'] == 1
assert last_review([review(4, 'APPROVED', who='ann')], [], 'me') is None

os.environ.update({f'GIT_{r}_{k}': v for r in ('AUTHOR', 'COMMITTER') for k, v in (('NAME', 't'), ('EMAIL', 't@localhost'))})
os.environ['GIT_CONFIG_GLOBAL'] = os.environ['GIT_CONFIG_SYSTEM'] = '/dev/null'


def g(*a):
    return subprocess.run(['git', *a], check=True, capture_output=True, text=True).stdout.strip()


def commit(path, text):
    with open(path, 'w') as f:
        f.write(text)
    g('add', path)
    g('commit', '-qm', f'{path}: {text[:20]!r}')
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
    head = commit('two.txt', 'two\n')
    # Plain push: the range starts at my last review.
    assert pick_start(None, root, head, 'origin')[0] == root
    assert pick_start(last, root, head, 'origin')[0] == last
    # The base moves and is merged into the PR: its files stay out of the range.
    g('switch', '-q', 'main')
    tip = commit('other.txt', 'other\n')
    g('switch', '-q', 'feat')
    g('merge', '-q', '--no-edit', 'main')
    merged = g('rev-parse', 'HEAD')
    start, _ = pick_start(last, tip, merged, 'origin')
    assert names(last, merged) == ['other.txt', 'two.txt']  # what the plain range would have reviewed
    assert names(start, merged) == ['two.txt']
    assert g('log', '--no-merges', '--format=%H', f'{start}..{merged}') == head
    # Rebased and force-pushed: only the new commit's file is left.
    g('switch', '-qc', 'rebased', head)
    g('rebase', '-q', 'main')
    rebased = g('rev-parse', 'HEAD')
    start, _ = pick_start(last, tip, rebased, 'origin')
    assert names(start, rebased) == ['two.txt']
    # Rebased with nothing new: an empty range.
    g('switch', '-qc', 'same', last)
    g('rebase', '-q', 'main')
    start, _ = pick_start(last, tip, g('rev-parse', 'HEAD'), 'origin')
    assert names(start, 'HEAD') == []
    # My last review conflicts with the new base, or its commit is gone: the whole PR.
    g('switch', '-q', 'main')
    clash = commit('one.txt', 'clash\n')
    assert pick_start(last, clash, rebased, 'origin')[0] == clash
    start, why = pick_start('f' * 40, tip, rebased, 'origin')
    assert start == tip and 'gone' in why

    # End to end with a stub gh, from a clone, for a follow-up round on the rebased branch.
    g('switch', '-q', 'rebased')
    g('update-ref', 'refs/pull/9/head', rebased)
    g('update-ref', 'refs/heads/main', tip)
    os.chdir('..')
    os.makedirs('o')
    os.rename('up', 'o/r')
    g('clone', '-q', 'o/r', 'clone')
    os.chdir('clone')
    g('fetch', '-q', 'origin', last)
    before = g('status', '--porcelain', '--branch')
    pr = {'number': 9, 'title': 'T', 'body': 'Adds two', 'url': 'u', 'state': 'OPEN', 'isDraft': False,
          'author': {'login': 'ann'}, 'labels': [], 'reviewDecision': '', 'baseRefName': 'main', 'headRefName': 'feat',
          'headRefOid': rebased, 'statusCheckRollup': []}
    ts = [thread('me', 1, path='mine.txt'), thread('me', 1, resolved=True, path='done.txt'), thread('bot', 4, path='bot.txt')]

    def fake_gh(*a):
        if a[:2] == ('api', 'user'):
            return json.dumps({'login': 'me'})
        if a[:2] == ('pr', 'view'):
            return json.dumps(pr)
        if a[1] == 'graphql':
            return ''.join(json.dumps({'data': {'repository': {'pullRequest': {'reviewThreads': {'nodes': [t]}}}}}) for t in ts)
        if '/reviews' in a[-1]:
            return json.dumps([review(1, 'CHANGES_REQUESTED', 'fix it', sha=last)]) + json.dumps([review(3, sha=rebased)])
        return json.dumps([{'user': {'login': 'ann'}, 'body': 'x' * 2000, 'created_at': '2026-12-02T00:00:00Z'}])

    def snap():
        buf = io.StringIO()
        with patch.object(snapshot, 'gh', fake_gh), contextlib.redirect_stdout(buf):
            code = snapshot.main(['https://github.com/o/r/pull/9', os.path.join(tmp, 'out')])
        return code, buf.getvalue()

    code, text = snap()
    assert code == 0, text
    assert f'HEAD_SHA={rebased}' in text and f'MERGE_BASE={tip}' in text and f'LAST={last}' in text
    assert 'two.txt' in text and 'one.txt |' not in text and 'is clean' in text and '0 commits behind' in text
    assert 'Your open threads (1)' in text and 'mine.txt' in text and 'done.txt' not in text and 'Other open threads (1)' in text
    assert '500 more characters' in text
    with open(os.path.join(tmp, 'out', 'pr-9-context.md')) as f:
        ctx = f.read()
    assert f'MERGE_BASE={tip}' in ctx and 'x' * 2000 in ctx and 'done.txt' in ctx
    assert g('status', '--porcelain', '--branch') == before
    # Merged with a merge commit: the head is in the base now, and the PR's own diff must still show.
    os.chdir('../o/r')
    g('switch', '-q', 'main')
    g('merge', '-q', '--no-ff', '--no-edit', 'refs/pull/9/head')
    pr.update(state='MERGED', mergeCommit={'oid': g('rev-parse', 'HEAD')})
    os.chdir('../../clone')
    code, text = snap()
    assert code == 4 and f'MERGE_BASE={tip}' in text and 'two.txt' in text and 'NO NEW CHANGES' not in text, text
    pr['author']['login'] = 'me'
    assert snap()[0] == 3
    os.chdir('/')

print('ok')
