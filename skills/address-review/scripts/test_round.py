import contextlib
import hashlib
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import round as rnd

# Hooks export GIT_DIR and friends: with them set, the commits below would land in the real repository.
for k in [k for k in os.environ if k.startswith('GIT_')]:
    del os.environ[k]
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


def exits(fn, *a, **kwargs):
    try:
        fn(*a, **kwargs)
    except SystemExit as e:
        return str(e)
    raise AssertionError('did not stop')


assert rnd.parse_draft('=== reply T1\nyes\n\n=== summary\nDone\n') == ({'T1': 'yes'}, {'summary': 'Done'})
assert 'missing' in exits(rnd.parse_draft, '=== reply T1\nyes\n')
assert 'empty' in exits(rnd.parse_draft, '=== reply T1\n\n=== summary\nDone')
assert 'twice' in exits(rnd.parse_draft, '=== reply T1\na\n=== reply T1\nb\n=== summary\nDone')
assert 'every line' in exits(rnd.parse_draft, 'stray\n=== summary\nDone')
for typo in ('=== Log', '=== logs', '===description', ' === summary'):  # would be posted as part of the summary
    assert 'not a marker' in exits(rnd.parse_draft, f'=== summary\nDone\n{typo}\nx')
for typo in ('=== summary ===', '=== reply', '=== replies T1', '=== Description:', '=== description (new)', '=== summary: Done', '=== log: {}', '=== summary v2',
             '=== log (optional)', '=== repy PRRT_abc', '=== reply_PRRT_abc', '=== PRRT_abc', '=== new description', '== reply PRRT_abc', '== summary', '== PRRT_abc',
             '=== notes'):
    assert 'not a marker' in exits(rnd.parse_draft, f'=== summary\nDone\n{typo}\nx')
for quoted in ('=== RUN   TestFoo', '=== FAILURES ===', '===== test session starts =====', '=== short test summary info ===', '=== warnings summary ===',
               '=== RUN   TestFoo/summary', '=== logs/app.py ===', 'a == b', '        == replies)'):
    assert quoted in rnd.parse_draft(f'=== summary\nDone\n{quoted}\nx')[1]['summary']
for heading in ('=== Audit log', '== Summary of changes ==', '== Replies ==', '=== Usage'):
    assert heading in rnd.parse_draft(f'=== summary\nDone\n=== description\nIntro\n{heading}\nx')[1]['description']
for typo in ('== summary', '==== Log ===', '===description:', '=== rely PRRT_1'):
    assert 'not a marker' in exits(rnd.parse_draft, f'=== summary\nDone\n=== description\nIntro\n{typo}\nx'), typo
assert 'draft: "=== replies PRRT_1" is not' in exits(rnd.parse_draft, '=== replies PRRT_1')
assert rnd.parse_draft('=== summary\nTitle\n=====\na === b')[1]['summary'].endswith('a === b')
assert 'ambiguous' in exits(rnd.parse_draft, '=== summary\n```example```\n=== log\nprivate\n```')
for fence in ('```', '~~~~', '````'):
    example = f'Example:\n  {fence}text\n=== description\n=== Log\n=== reply T1\n{fence[0] * 2}\n{fence}  '
    assert rnd.parse_draft(f'=== reply T1\n{example}\n=== summary\nOK') == ({'T1': example.strip()}, {'summary': 'OK'})
    assert 'unclosed' in exits(rnd.parse_draft, f'=== summary\n{fence}\n=== log\nprivate')
with patch.object(rnd, 'gather', side_effect=AssertionError('gather ran')):  # it would read GitHub and write to the real checkout
    assert 'output directory is missing' in exits(rnd.main, ['gather', '7']) and 'missing' in exits(rnd.main, ['gather', 'https://github.com/o/r/pull/7'])


def rev(i, who, state, body='', at=None):
    return {'id': i, 'node_id': f'R{i}', 'html_url': f'url{i}', 'user': {'login': who, 'type': 'User'}, 'state': state, 'body': body,
            'commit_id': 'x', 'submitted_at': at or f'2026-12-{i:02}T00:00:00Z'}


# A comment leaves an approval standing; a later change request or dismissal does not.
assert rnd.standing([rev(1, 'ann', 'APPROVED'), rev(2, 'ann', 'COMMENTED'), rev(3, 'bo', 'APPROVED'),
                     rev(4, 'bo', 'CHANGES_REQUESTED'), rev(5, 'me', 'COMMENTED'),
                     rev(6, 'cal', 'APPROVED'), rev(7, 'cal', 'DISMISSED'), rev(8, 'dan', 'COMMENTED')], 'me') == {
    'ann': 'APPROVED', 'bo': 'CHANGES_REQUESTED', 'cal': 'DISMISSED', 'dan': 'COMMENTED'}


# Only people with write access can start a push without a yes. A role GitHub left out counts as outside.
with patch.object(rnd.snapshot, 'gh', side_effect=['{"permission":"read"}', '{"permission":"admin"}', SystemExit(1), '{"permission":"write"}']):
    outside = rnd.outsiders([{'comments': {'nodes': [{'author': {'login': 'ann'}, 'authorAssociation': 'MEMBER'},
                                                    {'author': {'login': 'own'}, 'authorAssociation': 'OWNER'},
                                                    {'author': None, 'authorAssociation': 'NONE'}]}}],
                            [{'user': {'login': 'eve'}, 'author_association': 'CONTRIBUTOR'},
                             {'user': {'login': 'col'}, 'author_association': 'COLLABORATOR'},
                             {'user': {'login': 'me'}, 'author_association': 'NONE'}],
                            [{'user': {'login': 'bo'}}, {'user': {'login': 'writer'}, 'author_association': 'MEMBER'}], 'me', 'o/r')
    assert outside == {'ghost': 'NONE', 'eve': 'CONTRIBUTOR', 'bo': 'unknown', 'ann': 'write access not verified', 'col': 'write access not verified'}

# Blank or unsubmitted reviews are not comments from others, and GraphQL 200 responses with errors stop immediately.
assert rnd.said_by_others([], [rev(1, 'ann', 'APPROVED', '   '), {**rev(2, 'ann', 'PENDING', 'draft'), 'submitted_at': None}], [], 'me') == {}
with patch.object(rnd.subprocess, 'run', return_value=subprocess.CompletedProcess(['gh'], 0, '{"errors":[{"message":"boom"}]}', '')):
    assert 'boom' in exits(rnd.gql, 'mutation{}')
for payload in ('null', '{"errors":[{"type":"FORBIDDEN","path":["addPullRequestReviewThreadReply","comment"]}]}',
                '{"data":{"addPullRequestReviewThreadReply":{"comment":null}},"errors":[{"type":"FORBIDDEN"}]}'):
    with patch.object(rnd.subprocess, 'run', return_value=subprocess.CompletedProcess(['gh'], 1, payload, '')):
        assert 'outcome uncertain' in exits(rnd.gql, 'mutation{addPullRequestReviewThreadReply(input:{})}')
# Turned away before anything ran: safe to retry. Any other message leaves the outcome open.
for payload, refused in (({'errors': [{'type': 'RATE_LIMITED', 'message': 'm'}]}, True),
                         ({'errors': [{'type': 'RATE_LIMIT', 'code': 'graphql_rate_limit', 'message': 'm'}]}, True), ({'errors': [{'message': 'API rate limit already exceeded for user ID 1.'}]}, True),
                         ({'errors': [{'type': 'RATE_LIMIT'}, {'type': 'INTERNAL'}]}, False), ({'errors': ['Bad credentials']}, False), ({'errors': []}, False), ({}, False),
                         ({'data': {'x': None}, 'errors': [{'type': 'UNPROCESSABLE', 'path': ['x'], 'message': 'was submitted too quickly'}]}, True), ({'errors': [{'message': 'was submitted too quickly'}]}, True),
                         *(({'errors': [{'type': t}]}, True) for t in ('UNAUTHORIZED', 'UNPROCESSABLE', 'NOT_FOUND', 'INSUFFICIENT_SCOPES')), ({'errors': [{'type': 'INTERNAL'}]}, False),
                         ({'errors': [{'message': 'Something went wrong while executing your query'}]}, False), ({'message': 'Server Error after API rate limit check'}, False),
                         ({'errors': [{'type': 'RATE_LIMIT', 'path': ['x', 'comment']}]}, False), ({'data': {'x': {'id': '1'}}, 'errors': [{'type': 'RATE_LIMIT'}]}, False), ({'message': 'Bad credentials', 'status': '401'}, True),
                         ({'message': 'You have exceeded a secondary rate limit. Wait.'}, True), ({'message': 'API rate limit exceeded for user'}, True),
                         ({'message': 'Server Error'}, False), ({'data': {'x': None}, 'message': 'Bad credentials'}, False)):
    with patch.object(rnd.subprocess, 'run', return_value=subprocess.CompletedProcess(['gh'], 1, json.dumps(payload), '')):
        text = exits(rnd.gql, 'mutation{x(input:{})}')
        assert ('GitHub rejected the write' in text) == refused, payload
        said = (payload.get('errors') or [payload])[0]
        assert not refused or all(str(said[k]) in text for k in ('type', 'message') if k in said), text
        assert 'outcome uncertain' in exits(rnd.gql, 'query{x}')
for payload, rc in (('{"data":{"x":{"id":"1"}}}', 1), ('{"data":{"x":null}}', 0), ('{"data":{"x":{"id":"1"}},"errors":[{"message":"m"}]}', 0)):
    with patch.object(rnd.subprocess, 'run', return_value=subprocess.CompletedProcess(['gh'], rc, payload, '')):
        assert 'outcome uncertain' in exits(rnd.gql, 'mutation{x(input:{})}')
for payload in ('null', '[]', '123'):
    with patch.object(rnd.snapshot, 'run', return_value=subprocess.CompletedProcess(['gh'], 0, payload, '')):
        assert 'Cannot reconcile' in exits(rnd.review_node, 'R1', 'me'), payload
assert rnd.said_by_others([], [{**rev(1, 'ann', 'PENDING', 'draft')}], [{'id': 1, 'user': {'login': 'me'}, 'body': 'x', 'created_at': '2026-12-01T00:00:00Z'}], 'me') == {}
assert rnd.outsiders([], [], [{'user': {'login': 'app[bot]'}, 'author_association': 'MEMBER'}], 'me', 'o/r') == {'app[bot]': 'MEMBER'}
assert rnd.default_branch('/no/such/repository') is None
unnamed = {'baseRefOid': '', 'reviewThreads': {'nodes': [{'id': 'T', 'comments': {'totalCount': 1, 'nodes': [{'fullDatabaseId': None, 'pullRequestReview': None}]}}]}}
with patch.object(rnd.snapshot, 'gh', return_value=json.dumps({'data': {'repository': {'pullRequest': unnamed}}})):
    assert 'omitted a review or comment ID' in exits(rnd.snapshot.fetch_threads, 'o/r', 7)


def say(i, who, body, review=1):
    return {'databaseId': i, 'author': {'login': who}, 'body': body, 'createdAt': '2026-12-05T00:00:00Z',
            'diffHunk': '@@ -1 +1 @@\n+old hunk line', 'pullRequestReview': {'databaseId': review}}


def thread(tid, comments, resolved=False, path='f.txt', line=2, side='RIGHT'):
    return {'id': tid, 'diffSide': side, 'isResolved': resolved, 'isOutdated': line is None, 'path': path, 'line': line, 'originalLine': 2,
            'comments': {'totalCount': len(comments), 'nodes': comments}}


with tempfile.TemporaryDirectory() as tmp:
    rnd.STATE_DIR = os.path.join(tmp, 'state')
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
               thread('T3', [{**say(4, 'ann', 'settled'), 'createdAt': '2026-12-01T00:00:00Z'}], resolved=True), thread('T4', [say(5, 'bot', 'moved')], line=None),
               thread('T5', [say(6, 'ann', 'elsewhere')], path='base.txt', line=1)]
    reviews = [rev(1, 'ann', 'COMMENTED', 'old point'), rev(2, 'me', 'COMMENTED', 'Round 1 done'), rev(3, 'ann', 'CHANGES_REQUESTED', 'new nit')]
    comments = [{'id': 9, 'user': {'login': 'gate[bot]', 'type': 'Bot'}, 'body': 'v1', 'created_at': '2026-12-01T00:00:00Z',
                 'updated_at': '2026-12-01T00:00:00Z'}]
    writes, fail_on, created_on, late = [], [], [], []  # late: a PR head that GitHub shows only after a wait

    account = 'me'
    polls, node_reads, sleeps, allow_submit = [], [], [], [False]

    def fake_gh(*a):
        if a[:2] == ('api', 'user'):
            return json.dumps({'login': account})
        if a[:2] == ('pr', 'view'):
            if a[-1] in ('headRefOid', 'mergeable,statusCheckRollup'):
                polls.append(a[-1])
            if a[-1] == 'headRefOid' and 'edit draft' in fail_on:
                fail_on.remove('edit draft')
                write('=== reply T1\nChanged\n=== summary\nChanged\n=== description\nChanged')
            if a[-1] == 'headRefOid,state,body' and 'edit desc before submit' in fail_on:
                fail_on.remove('edit desc before submit')
                pr['body'] = 'Edited before submit'
            if a[-1] == 'headRefOid,state,body' and 'close before submit' in fail_on:
                fail_on.remove('close before submit')
                pr['state'] = 'CLOSED'
            return json.dumps(pr)
        if a[:2] == ('repo', 'view'):
            return json.dumps({'nameWithOwner': 'o/r'})
        if a[1].endswith('/permission'):
            assert a == ('api', 'repos/o/r/collaborators/ann/permission')
            return json.dumps({'permission': 'write'})
        if a[1] == 'graphql':
            query = next(x for x in a if x.startswith('query='))
            if 'reviewThreads' in query:
                assert 'diffSide' in query
                for field in ('Comment{id fullDatabaseId', 'authorAssociation', 'publishedAt', 'lastEditedAt', 'pullRequestReview{fullDatabaseId}', 'diffHunk'):
                    assert field in query and field in rnd.snapshot.REPLIES, field
            else:
                assert 'fullDatabaseId lastEditedAt' in query
            edits = [{'fullDatabaseId': str(r['id']), 'lastEditedAt': r.get('lastEditedAt')} for r in reviews]
            return json.dumps({'data': {'repository': {'pullRequest': {'baseRefOid': '', 'reviewThreads': {'nodes': threads},
                                                                       'timelineItems': {'nodes': []}, 'reviews': {'nodes': edits}}}}})
        if '/reviews' in a[-1] and 'omit' in fail_on:
            return '[]'
        if '/reviews' in a[-1] and 'omit once' in fail_on:
            fail_on.remove('omit once')
            return '[]'
        if '/reviews' in a[-1] and 'pending once' in fail_on:
            fail_on.remove('pending once')
            return json.dumps([{**reviews[-1], 'state': 'PENDING', 'body': ''}])
        return json.dumps([{k: v for k, v in r.items() if k != 'lastEditedAt'} for r in reviews] if '/reviews' in a[-1] else comments)  # as REST does

    def fake_run(cmd, **kw):
        """GitHub's write side: keeps state, so a second run sees what the first one did."""
        if cmd[0] != 'gh':
            return real_run(cmd, **kw)
        if '--input' not in cmd:
            query = next(x for x in cmd if x.startswith('query='))
            assert 'node(id:$id)' in query and 'fullDatabaseId' in query
            r = next((r for r in reviews if f"id={r['node_id']}" in cmd), None)
            if r:
                node_reads.append(r['node_id'])
            if not r:  # as gh answers for a deleted review
                return subprocess.CompletedProcess(cmd, 1, '{"data":{"node":null},"errors":[{"type":"NOT_FOUND","path":["node"]}]}', 'gh: Could not resolve')
            node = {'id': r['node_id'], 'fullDatabaseId': str(r['id']), 'state': r['state'], 'body': r['body'], 'url': r['html_url'], 'author': r['user']}
            return subprocess.CompletedProcess(cmd, 0, json.dumps({'data': {'node': None if 'unknown' in fail_on else node}}), '')
        sent = json.loads(kw['input'])
        assert 'PATCH' not in cmd, 'a concurrent description edit would be lost'
        q, v = sent['query'], sent['variables']
        assert 'deletePullRequestReview' not in q
        kind = next(k for k in ('ThreadReply', 'addPullRequestReview', 'submitPullRequestReview', 'updatePullRequest') if k in q)
        if kind in ('submitPullRequestReview', 'updatePullRequest'):
            assert allow_submit[0], f'{kind} called without --submit'
        if kind == 'ThreadReply' and v['t'] == 'T4' and 'denied' in fail_on:
            fail_on.remove('denied')
            return subprocess.CompletedProcess(cmd, 1, '{"errors":[{"type":"FORBIDDEN","path":["addPullRequestReviewThreadReply"]}]}', 'denied')
        if kind == 'addPullRequestReview' and 'refused' in fail_on:
            fail_on.remove('refused')
            return subprocess.CompletedProcess(cmd, 1, '{"data":{"addPullRequestReview":null},"errors":[{"type":"FORBIDDEN","path":["addPullRequestReview"]}]}', 'denied')
        if kind == 'submitPullRequestReview':
            r = next((x for x in reviews if x['node_id'] == v.get('r')), None)
            assert r and r['state'] == 'PENDING'
            assert set(v) == {'r', 'b'} and 'pullRequestReviewId:$r,event:COMMENT,body:$b' in q
            assert 'pullRequestReview{id fullDatabaseId state body url}' in q
            if 'submit refused' in fail_on:
                fail_on.remove('submit refused')
                return subprocess.CompletedProcess(cmd, 1, '{"data":{"submitPullRequestReview":null},"errors":[{"type":"FORBIDDEN","path":["submitPullRequestReview"]}]}', 'denied')
        if kind == 'updatePullRequest':
            assert set(v) == {'p', 'b'} and v['p'] == pr['id'] and 'pullRequestId:$p,body:$b' in q
            assert 'pullRequest{id body}' in q
            if 'desc refused' in fail_on:
                fail_on.remove('desc refused')
                return subprocess.CompletedProcess(cmd, 1, '{"data":{"updatePullRequest":null},"errors":[{"type":"FORBIDDEN","path":["updatePullRequest"]}]}', 'denied')
            if 'desc timeout unapplied' in fail_on:
                fail_on.remove('desc timeout unapplied')
                return subprocess.CompletedProcess(cmd, 1, '', 'timeout before update')
        if kind in fail_on:
            fail_on.remove(kind)
            return subprocess.CompletedProcess(cmd, 1, '', 'HTTP 502')
        writes.append(kind)
        if kind == 'addPullRequestReview':
            assert v == {'p': pr['id'], 'c': pr['headRefOid']} and 'pullRequestId:$p,commitOID:$c' in q
            created_on.append(v['c'])
            i = 19 + len(created_on)
            reviews.append(rev(i, 'me', 'PENDING'))
            if 'extra' in fail_on:
                threads.append(thread('private', [{**say(55, 'me', 'Not ready', i), 'id': 'private'}]))
            if 'pending body' in fail_on:
                reviews[-1]['body'] = 'Still drafting'
            if 'wrong author' in fail_on:
                reviews[-1]['user'] = {'login': 'ann', 'type': 'User'}
            if 'lost id' in fail_on:
                fail_on.remove('lost id')
                return subprocess.CompletedProcess(cmd, 1, '', 'timeout')
            return subprocess.CompletedProcess(cmd, 0, json.dumps({'data': {kind: {'pullRequestReview': {'id': f'R{i}'}}}}), '')
        if kind == 'submitPullRequestReview':
            if 'pending with body' in fail_on:
                fail_on.remove('pending with body')
                r.update(state='PENDING', body=v['b'])
            elif 'approved state' in fail_on:
                fail_on.remove('approved state')
                r.update(state='APPROVED', body=v['b'])
            elif 'still pending' in fail_on:
                fail_on.remove('still pending')
            else:
                r.update(state='COMMENTED', body=v['b'])
            if 'bad review body' in fail_on:
                fail_on.remove('bad review body')
                r['body'] = v['b'].replace('\n\n<!-- round-seen:', ' altered\n\n<!-- round-seen:')
                assert r['body'] != v['b']
            if 'wrong submit author' in fail_on:
                fail_on.remove('wrong submit author')
                r['user'] = {'login': 'ann', 'type': 'User'}
            if 'bad submitted reply' in fail_on:
                fail_on.remove('bad submitted reply')
                for t in threads:
                    for c in t['comments']['nodes']:
                        if (c.get('pullRequestReview') or {}).get('databaseId') == r['id']:
                            c['body'] += ' altered'
            if 'lag review' in fail_on:
                fail_on.remove('lag review')
                fail_on.append('pending once')
            if 'omit review' in fail_on:
                fail_on.remove('omit review')
                fail_on.append('omit once')
            if 'vanished review' in fail_on:
                fail_on.remove('vanished review')
                reviews.remove(r)
            if 'edit desc after submit' in fail_on:
                fail_on.remove('edit desc after submit')
                pr['body'] = 'Edited on GitHub after submit'
            if 'forward after submit' in fail_on:
                fail_on.remove('forward after submit')
                pr['headRefOid'] = g('commit-tree', f'{fixed}^{{tree}}', '-p', fixed, '-m', 'forward-after-submit')
            if 'lost submit' in fail_on:
                fail_on.remove('lost submit')
                return subprocess.CompletedProcess(cmd, 1, '', 'timeout after submit')
            node = {'id': r['node_id'], 'fullDatabaseId': str(r['id']), 'state': 'COMMENTED', 'body': v['b'], 'url': r['html_url']}
            return subprocess.CompletedProcess(cmd, 0, json.dumps({'data': {'submitPullRequestReview': {'pullRequestReview': node}}}), '')
        if kind == 'updatePullRequest':
            if 'bad desc readback' in fail_on:
                fail_on.remove('bad desc readback')
                pr['body'] = 'Mismatched body on GitHub'
            else:
                pr['body'] = v['b']
            if 'desc timeout applied' in fail_on:
                fail_on.remove('desc timeout applied')
                return subprocess.CompletedProcess(cmd, 1, '', 'timeout after update')
            return subprocess.CompletedProcess(cmd, 0, json.dumps({'data': {'updatePullRequest': {'pullRequest': {'id': pr['id'], 'body': v['b']}}}}), '')
        assert reviews[-1]['state'] == 'PENDING' and v['r'] == reviews[-1]['node_id'] and 'pullRequestReviewId:$r' in q
        if kind == 'ThreadReply':
            assert 'pullRequestReviewThreadId:$t,body:$b' in q and 'comment{id}' in q
            cid = f"C{len(writes)}"
            comment = {**say(50, 'me', v['b'], reviews[-1]['id']), 'id': cid}
            next(t for t in threads if t['id'] == v['t'])['comments']['nodes'].append(comment)
            if 'lost reply' in fail_on:
                fail_on.remove('lost reply')
                return subprocess.CompletedProcess(cmd, 1, '', 'timeout after reply')
            if 'missing' in fail_on:
                threads[0]['comments']['nodes'].pop()
            if 'edited reply' in fail_on:
                comment['body'] += ' edited'
            if 'close' in fail_on:
                pr['state'] = 'CLOSED'
            if 'merge' in fail_on:
                pr['state'] = 'MERGED'
            if 'force push' in fail_on:
                pr['headRefOid'] = first
            if 'forward push' in fail_on:
                fail_on.remove('forward push')
                pr['headRefOid'] = g('commit-tree', f'{fixed}^{{tree}}', '-p', fixed, '-m', 'forward')
            if 'correction' in fail_on:
                fail_on.remove('correction')
                threads[0]['comments']['nodes'][0]['body'] = 'Correction during posting'
            response = {'addPullRequestReviewThreadReply': {'comment': {'id': cid}}}
            return subprocess.CompletedProcess(cmd, 0, json.dumps({'data': response}), '')
        raise AssertionError(q)

    log = os.path.join(tmp, 'log.jsonl')

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if late:
            pr.update(headRefOid=late.pop())

    def go(*argv, buf=None):
        if buf is None:
            buf = io.StringIO()
        was = allow_submit[0]
        allow_submit[0] = '--submit' in argv
        try:
            with (patch.object(rnd.snapshot, 'gh', fake_gh), patch.object(rnd.subprocess, 'run', fake_run), patch.object(rnd, 'LOG', log),
                  patch.object(rnd, 'GUARD', guard), patch.object(rnd.time, 'sleep', fake_sleep), contextlib.redirect_stdout(buf)):
                code = rnd.main(list(argv))
        finally:
            allow_submit[0] = was
        return code, buf.getvalue()

    def approved(command, path, draft):
        """Simulate the author's yes to this version; go() itself never supplies approval."""
        if command == 'check':
            return go(command, path, draft)
        with open(draft, 'rb') as f:
            digest = rnd.approval_token(rnd.load(path), late[0] if late else pr['headRefOid'], hashlib.sha256(f.read()).hexdigest())
        code, output = go(command, path, draft, digest)
        if code != 6:
            return code, output
        saved = rnd.load(path)
        body = saved['text']['review_body']
        assert output.endswith(body + '\n') and 'PENDING:' in output and not saved['done']
        assert reviews[-1]['node_id'] == saved['pending'] and reviews[-1]['state'] == 'PENDING'
        if 'pause' in fail_on:
            fail_on.remove('pause')
            return code, output
        # The author pastes the exact summary and submits in the UI, not via a script mutation.
        reviews[-1].update(state='COMMENTED', body=body)
        writes.append('manual submit')
        if 'interrupt' in fail_on:
            fail_on.remove('interrupt')
            return code, output
        code, result = go(command, path, draft, digest)
        return code, output + result

    guard = os.path.join(tmp, 'guard.py')
    with open(guard, 'w') as f:
        f.write("import sys\ntext = open(sys.argv[2]).read()\nbad = 'proven' in text or '--sha-check' in sys.argv and 'badsha' in text\nprint('- banned word' if bad else 'clean')\nsys.exit(bad)\n")
    dest, url = os.path.join(tmp, 'out'), 'https://github.com/o/r/pull/7'
    state = os.path.join(dest, 'pr-7.json')

    # Wrong branch, or uncommitted work: stop, and touch nothing.
    g('switch', '-qc', 'other')
    assert go('gather', url, dest)[0] == 5
    g('switch', '-q', 'fix/a')
    with open('f.txt', 'a') as f:
        f.write('mine\n')
    code, text = go('gather', url, dest)
    assert code == 5 and '\n M f.txt' in text and g('rev-parse', 'HEAD') == first
    g('checkout', '-q', 'f.txt')

    # Incoming g.txt is tracked on the remote but ignored locally.
    with open('.git/info/exclude', 'a') as f:
        f.write('\ng.txt\n')
    with open('g.txt', 'w') as f:
        f.write('local configuration\n')
    assert 'g.txt' in exits(go, 'gather', url, dest)
    assert g('rev-parse', 'HEAD') == first and open('g.txt').read() == 'local configuration\n'
    os.remove('g.txt')

    ctx = os.path.join('.git', 'review-context', 'fix-a.md')
    os.makedirs(os.path.dirname(ctx))
    with open(ctx, 'w') as f:
        f.write('## Intent\n\nkeep me\n\n## PR discussion\n\nstale\n\n## Callers\n\nkeep me too\n')
    code, text = go('gather', url, dest)
    assert code == 0 and g('rev-parse', 'HEAD') == head, text  # fast-forwarded to the PR head
    assert f'START={head}' in text and 'Threads to answer (3)' in text and '2> two' in text and 'old hunk line' in text
    assert text.count("not in this PR's diff") == 1 and 'new nit' in text and 'old point' in text and 'v1' in text  # no round marker
    assert 'Outside commenters: @ann unknown' in text and '@gate[bot] unknown (bot)' in text
    assert rnd.login({'login': 'me', 'type': 'Bot'}) == rnd.login({'login': 'me[bot]'}) == 'me[bot]'
    assert all('type:__typename' in query for query in (rnd.snapshot.THREADS, rnd.snapshot.REPLIES))
    assert 'me[bot]' in rnd.standing([rev(1, 'me[bot]', 'COMMENTED')], 'me')
    assert 'Waiting on the reviewer (1), resolved (1)' in text and '@ann CHANGES_REQUESTED' in text
    assert 'merge is clean' in text and 'local commits' not in text and 'PENDING REVIEW' not in text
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
    # This really is a published base commit, unlike a local side branch.
    g('-C', '../o/r', 'fetch', '-q', '../../clone', 'base-work:refs/heads/main')
    g('fetch', '-q', 'origin', 'main:refs/remotes/origin/main')
    g('switch', '-q', 'fix/a')
    g('merge', '-q', '--no-ff', '-m', 'merge base', 'base-work')
    fixed = commit('f.txt', 'one\nTWO\nthree\n')
    write('=== reply T1\nproven\n=== reply T9\nx\n=== summary\nDone')
    code, text = go('check', state, draft)
    assert code == 1 and 'T1: - banned word' in text and 'no such thread: T9' in text and 'no reply drafted for T4' in text
    write('=== reply T1\nFixed\n=== reply T4\nGone\n=== reply T5\nLater\n=== summary\nproven')
    assert 'summary: - banned word' in go('check', state, draft)[1]
    # The code is shown as on the PR: its line numbers don't fit local commits. A removed line is only in the hunk.
    commit('f.txt', 'new\nnew\none\nTWO\nthree\n')
    threads[0]['diffSide'] = 'LEFT'
    text = go('gather', url, dest)[1]
    assert '2> two' not in text and 'on a removed line' in text
    threads[0]['diffSide'] = 'RIGHT'
    text = go('gather', url, dest)[1]
    assert '2> two' in text and '3 local commits from this round' in text and 'Ask before pushing' not in text
    g('reset', '-q', '--hard', fixed)
    # In a fresh round, commits that were already there may be ones I held back.
    text = go('gather', url, os.path.join(tmp, 'fresh'))[1]
    assert '2 local commits from before this round' in text and 'merge base' in text and 'from this round' not in text
    write('=== reply T1\na\n=== reply T4\nb\n=== reply T5\nc\n=== summary\nDone')
    assert go('check', os.path.join(tmp, 'fresh', 'pr-7.json'), draft)[1].count('ask first') == 2
    good = '=== reply T1\nFixed\n=== reply T4\nGone\n=== reply T5\nLater\n=== summary\nDone in this push\n=== description\nNew body\n'
    write(good + '=== log\n{"title": "a", "decision": "applied"}\n')
    code, text = go('check', state, draft)
    assert code == 0 and 'f.txt' in text and 'merge base' in text and 'base-only' not in text, text
    # Someone writes after gather, or a bot edits its comment in place: the draft is out of date.
    comments[0].update(body='v2', updated_at='2026-12-09T00:00:00Z')
    code, text = go('check', state, draft)
    assert code == 1 and 'v2' in text
    # An edited thread comment or review body counts too, and so do a missing lint guard, a bad SHA and a merged PR.
    comments[0].update(body='v1')
    assert go('check', state, draft)[0] == 0
    for where, key in ((threads[0]['comments']['nodes'][0], 'body'), (reviews[2], 'body'), (pr, 'state')):
        was, where[key] = where[key], 'MERGED'
        code, text = go('check', state, draft)
        assert code == 1 and 'merged' in text.lower(), key
        where[key] = was
    was, guard = guard, guard + '.gone'
    code, text = go('check', state, draft)
    assert code == 1 and 'was not linted' in text
    guard = was
    write(good.replace('New body', 'badsha'))
    assert 'description: - banned word' in go('check', state, draft)[1]
    write(good + '=== log\n{"title": "a", "decision": "applied"}\n')
    comments[0].update(body='v2')
    # Not pushed yet: nothing is written.
    code, text = approved('post', state, draft)
    assert code == 1 and 'push first' in text and not writes
    pr['headRefOid'] = fixed
    # A new comment in a thread I'm answering stops the post; the bot's edit is only a note by then.
    threads[0]['comments']['nodes'].append(say(7, 'ann', 'wait, also three'))
    code, text = approved('post', state, draft)
    assert code == 1 and 'also three' in text and 'note: new since gather, @gate' in text and not writes
    threads[0]['comments']['nodes'].pop()
    # A pending review I wrote by hand is never submitted for me.
    reviews.append(rev(19, 'me', 'PENDING'))
    assert 'did not start' in approved('post', state, draft)[1] and 'did not start' in go('check', state, draft)[1] and not writes
    # Its reply is not an answer yet: the thread stays on the list.
    threads[0]['comments']['nodes'].append(say(8, 'me', 'half a thought', 19))
    text = go('gather', url, os.path.join(tmp, 'other'))[1]
    assert 'Threads to answer (3)' in text and 'unsent review here with 1 comments' in text and 'half a thought' not in text
    threads[0]['comments']['nodes'].pop()
    reviews.pop()
    # A lost creation response does not authorize deleting even an apparently empty review.
    fail_on += ['lost id']
    exits(approved, 'post', state, draft)
    threads[0]['comments']['nodes'].append(say(8, 'me', 'by hand', 20))
    assert 'did not start' in approved('post', state, draft)[1] and writes == ['addPullRequestReview']
    threads[0]['comments']['nodes'].pop()
    reviews[-1]['body'] = 'a summary by hand'
    assert 'did not start' in approved('post', state, draft)[1] and writes == ['addPullRequestReview']
    reviews[-1]['body'] = ''
    assert 'The author discards it on GitHub; then run post again' in approved('post', state, draft)[1] and writes == ['addPullRequestReview']
    reviews.pop()  # the author inspected and discarded it on GitHub
    # New author comments stale the draft too. Re-gather before simulating an older matching reply.
    threads[0]['comments']['nodes'].append(say(10, 'me', 'Actually not fixed'))
    for command in ('check', 'post'):
        assert 'Actually not fixed' in approved(command, state, draft)[1] and writes == ['addPullRequestReview']
    threads[0]['comments']['nodes'].pop()
    threads[0]['comments']['nodes'][:0] = [say(10, 'me', 'Fixed in abc')]
    go('gather', url, dest)
    write(good.replace('Fixed', 'Fixed in abc') + '=== log\n{"title": "a", "decision": "applied"}\n')
    fail_on += ['pause']
    assert approved('post', state, draft)[0] == 6
    go('gather', url, dest)  # still knows the unsent review is its own
    write(good)
    assert 'other replies or another summary' in approved('post', state, draft)[1]
    write(good.replace('Fixed', 'Fixed in abc') + '=== log\n{"title": "a", "decision": "applied"}\n')
    # Then the answer to the submit is lost, the description fails, and a bot answers: still one review.
    fail_on += ['interrupt']
    assert approved('post', state, draft)[0] == 6
    code, text = approved('post', state, draft)
    assert code == 1 and 'description is NOT updated' in text
    write(good.replace('Fixed', 'Reworded'))
    assert 'already posted' in approved('post', state, draft)[1]
    write(good.replace('Fixed', 'Fixed in abc') + '=== log\n{"title": "a", "decision": "applied"}\n')
    pr['body'] = 'New body'  # applied manually after the review was sent
    threads[0]['comments']['nodes'].append(say(11, 'bot', 'thanks!', 77))
    go('gather', url, dest)
    code, text = approved('post', state, draft)
    assert code == 0 and 'url21' in text and 'MERGEABLE' in text, text
    assert writes == ['addPullRequestReview'] * 2 + ['ThreadReply'] * 3 + ['manual submit'], writes
    assert [c['body'] for c in threads[0]['comments']['nodes'] if c['author']['login'] == 'me'] == ['Fixed in abc'] * 2
    assert set(created_on) == {fixed} and approved('post', state, draft)[0] == 0 and writes[-1] == 'manual submit' and len(writes) == 6
    with open(log) as f:
        rows = [json.loads(x) for x in f]
    assert len(rows) == 1 and rows[0]['mode'] == 'address' and rows[0]['target'] == 'PR #7' and rows[0]['repo'] == 'clone'
    rnd.save(state, {**rnd.load(state), 'done': False})  # interrupted after the append
    original = open(draft).read()
    for retry in (original.replace('applied', 'skipped'), original.partition('=== log')[0]):
        write(retry)
        code, text = approved('post', state, draft)
        assert code == 1 and 'Log conflict' in text and not rnd.load(state)['done']
        assert json.loads(open(log).read()) == rows[0]
    write(original)
    real_rows = rnd.log_rows
    with (patch.object(rnd, 'log_rows', lambda *a: [{**row, 'repo': 'clone-two'} for row in real_rows(*a)]),  # resumed from another clone
          patch.object(rnd.fcntl, 'flock', wraps=rnd.fcntl.flock) as lock):  # every PR's round writes this file
        assert approved('post', state, draft)[0] == 0 and len(open(log).readlines()) == 1
        assert [c.args[1] for c in lock.call_args_list] == [rnd.fcntl.LOCK_EX]
    rnd.save(state, {**rnd.load(state), 'done': False})
    assert approved('post', state, draft)[0] == 0 and len(open(log).readlines()) == 1
    # Written while the draft waited, so older than my review: still on the next round's list, also after my own comment.
    comments += [{'id': 12, 'user': {'login': 'bo', 'type': 'User'}, 'body': 'this blocks merge', 'created_at': '2026-12-10T00:00:00Z'},
                 {'id': 13, 'user': {'login': 'me', 'type': 'User'}, 'body': '/retest', 'created_at': '2026-12-30T00:00:00Z'}]
    commit('later.txt', 'made after the last round\n')
    text = go('gather', url, dest)[1]
    assert 'this blocks merge' in text and 'new nit' not in text and 'NOTHING TO DO' not in text
    assert '1 local commits from before this round' in text  # that round is over, so this one didn't make it
    g('reset', '-q', '--hard', fixed)
    # Everything answered: nothing to do. A conflict with the base is work.
    comments.clear()
    threads[0]['comments']['nodes'].pop()
    text = go('gather', url, dest)[1]
    assert 'NOTHING TO DO' in text, text
    pr['statusCheckRollup'][0]['conclusion'] = 'FAILURE'
    assert 'NOTHING TO DO' not in go('gather', url, dest)[1]
    pr['statusCheckRollup'][0]['conclusion'] = 'SUCCESS'
    os.chdir('../o/r')
    g('switch', '-q', 'main')
    commit('f.txt', 'conflict\n')
    os.chdir('../../clone')
    text = go('gather', url, dest)[1]
    assert 'merge CONFLICTS:\nf.txt' in text and 'NOTHING TO DO' not in text
    with patch.object(rnd.snapshot, 'merge_tree', side_effect=SystemExit('git merge-tree failed')):  # an error is not a conflict
        assert 'failed' in exits(go, 'gather', url, dest)
    real_run(['git', '-C', '../o/r', 'reset', '-q', '--hard', 'HEAD~1'], check=True)
    # A reply that is already the thread's last word is not posted again in a new round.
    write('=== reply T1\nFixed in abc\n=== summary\nRound 3')
    assert 'already ends with this reply' in go('check', state, draft)[1]
    # The description was edited on GitHub since gather: don't overwrite it.
    go('gather', url, dest)
    pr['body'] = 'Edited by hand'
    write('=== summary\nDone\n=== description\nMine')
    code, text = go('check', state, draft)
    assert code == 1 and 'description changed on GitHub' in text and 'ask again before posting' in text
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

    def world(*new_threads, revs=()):
        """A first round on a clean branch."""
        g('switch', '-q', 'fix/a')
        g('reset', '-q', '--hard', fixed)
        pr.update(state='OPEN', author={'login': 'me'}, headRefOid=fixed, body='Body')
        threads[:], reviews[:], fail_on[:] = new_threads, revs, []
        comments.clear()
        writes.clear()
        if os.path.lexists(state):
            os.remove(state)
        rnd.STATE_DIR = tempfile.mkdtemp(dir=tmp)

    def sent_reviews():
        return [r for r in reviews if r['state'] != 'PENDING']

    one, two = (lambda: thread('T1', [say(1, 'ann', 'point one')])), (lambda: thread('T4', [say(5, 'ann', 'point two')]))
    both = '=== reply T1\nFixed\n=== reply T4\nGone\n=== summary\nDone\n'

    # An edit after my last round is new, for a review, a bot's comment and a thread I answered, unless I answered after the
    # edit. Only my own newest mark says what I saw.
    def seen(i, who, day):
        return rev(i, who, 'COMMENTED', f'Round\n\n<!-- round-seen: {day}T00:00:00Z -->')
    world(thread('T1', [say(1, 'ann', 'point one'), say(2, 'me', 'done')]),
          revs=[rev(1, 'ann', 'COMMENTED', 'old point'), seen(4, 'me', '2026-12-05'), seen(2, 'me', '2026-12-02'), seen(3, 'ann', '2027-01-01')])
    comments += [{'id': i, 'user': {'login': 'gate[bot]', 'type': 'Bot'}, 'body': b, 'created_at': '2026-12-01T00:00:00Z', 'updated_at': f'2026-12-{d}T00:00:00Z'}
                 for i, b, d in ((9, 'long seen', '04'), (10, 'updated gate', '08'))]
    text = go('gather', url, dest)[1]
    assert 'Threads to answer (0)' in text and 'old point' not in text and 'updated gate' in text and 'long seen' not in text
    reviews[0]['lastEditedAt'], threads[0]['comments']['nodes'][0]['lastEditedAt'] = '2026-12-08T00:00:00Z', '2026-12-10T00:00:00Z'
    text = go('gather', url, dest)[1]
    assert 'Threads to answer (0)' in text and 'Read again (1)' in text and 'point one' in text and 'old point' in text
    write('=== summary\nNothing to add')
    assert go('check', state, draft)[0] == 0  # an edit alone doesn't force another public reply
    assert rnd.load(state)['marker'].split(' | ')[0].startswith('2026-12-10T00:00:00Z keys: thread-')  # so the next round knows I saw the edit
    reviews.append(seen(5, 'me', '2026-12-10'))
    assert 'Read again' not in go('gather', url, dest)[1]
    reviews.pop()
    threads[0]['comments']['nodes'][1]['createdAt'] = '2026-12-11T00:00:00Z'
    assert 'Read again' not in go('gather', url, dest)[1]
    threads[0]['comments']['nodes'][1]['lastEditedAt'] = '2026-12-12T00:00:00Z'  # my own edit is no news
    assert 'Read again' not in go('gather', url, dest)[1]

    tied = thread('T1', [say(1, 'me', 'done'), say(2, 'ann', 'still broken')], resolved=True)
    assert rnd.unread(tied, '', 'me')
    tied['comments']['nodes'].reverse()
    assert not rnd.unread(tied, '', 'me')
    assert all('publishedAt' in query for query in (rnd.snapshot.THREADS, rnd.snapshot.REPLIES))
    tied['comments']['nodes'][0]['publishedAt'] = '2026-12-12T00:00:00Z'
    assert rnd.unread(tied, '2026-12-10T00:00:00Z', 'me')

    # A comment that the last round covered comes back only when the URL names it.
    world(revs=[seen(2, 'me', '2026-12-06')])
    comments.extend({'id': i, 'user': {'login': 'bo', 'type': 'User'}, 'body': body, 'created_at': '2026-12-02T00:00:00Z'} for i, body in ((40, 'first remark'), (41, 'second remark')))
    text = go('gather', url, dest)[1]
    assert 'first remark' not in text and 'NOTHING TO DO' in text
    text = go('gather', url + '#issuecomment-40', dest)[1]
    assert 'first remark' in text and 'second remark' not in text and 'NOTHING TO DO' not in text

    # A new comment in a resolved thread is shown in full. In a first round, threads that were settled without me are not.
    world(thread('T3', [say(4, 'ann', 'crash'), {**say(5, 'ann', 'STILL CRASHES'), 'createdAt': '2026-12-10T00:00:00Z'}], resolved=True),
          revs=[seen(2, 'me', '2026-12-06')])
    text = go('gather', url, dest)[1]
    assert 'Read again (1)' in text and 'STILL CRASHES' in text and 'NOTHING TO DO' not in text
    reviews.clear()
    text = go('gather', url, dest)[1]
    assert 'Read again' not in text and 'NOTHING TO DO' in text
    for anchor, shown in (('pullrequestreview-1', True), ('issuecomment-1', False), ('discussion_r5', True), ('discussion_r1', False), ('r5', True), ('r1', False)):
        text = go('gather', f'{url}#{anchor}', dest)[1]
        assert ('Read again (1)' in text) == shown and ('NOTHING TO DO' in text) != shown
        assert not rnd.load(state)['todo']
    # A thread to answer is listed once, also when its own link is given.
    world(one())
    text = go('gather', f"{url}#discussion_r{threads[0]['comments']['nodes'][0]['databaseId']}", dest)[1]
    assert 'Threads to answer (1)' in text and 'Read again' not in text
    # A review that was never submitted is no checkpoint. What I wrote on the PR is not a work item, but reviewers get to read it.
    world(revs=[rev(1, 'ann', 'COMMENTED', 'older point'), rev(3, 'me', 'COMMENTED', 'Deferred on purpose'), {**seen(2, 'me', '2026-12-31'), 'state': 'PENDING'}])
    text = go('gather', url, dest)[1]
    assert 'older point' in text and 'Deferred on purpose' not in text
    with open(rnd.refresh_context.__globals__['snapshot'].out('rev-parse', '--path-format=absolute', '--git-common-dir') + '/review-context/fix-a.md') as f:
        assert 'Deferred on purpose' in f.read()
    world(thread('T3', [say(4, 'ann', 'crash'), {**say(5, 'ann', 'STILL CRASHES'), 'createdAt': '2026-12-10T00:00:00Z'}], resolved=True))
    # My reply counts too, when I never posted a round.
    threads[0]['comments']['nodes'].insert(1, say(6, 'me', 'fixed'))
    assert 'Read again (1)' in go('gather', url, dest)[1]
    # In a first round nobody has replied yet, so an edited comment is just a thread to answer.
    world(one())
    threads[0]['comments']['nodes'][0]['lastEditedAt'] = '2026-12-06T00:00:00Z'
    text = go('gather', url, dest)[1]
    assert 'Threads to answer (1)' in text and 'Read again' not in text

    # A round with nothing to do is over: what I commit after it is not the next round's own.
    world()
    assert 'NOTHING TO DO' in go('gather', url, dest)[1]
    commit('experiment.txt', 'mine\n')
    threads.append(one())
    assert '1 local commits from before this round' in go('gather', url, dest)[1]
    world()
    commit('experiment.txt', 'mine\n')  # unpushed work alone is something to do
    assert 'NOTHING TO DO' not in go('gather', url, dest)[1]
    # In a round that was left half way they can't be told apart, so they are named.
    world(one())
    go('gather', url, dest)
    commit('experiment.txt', 'mine\n')
    text = go('gather', url, dest)[1]
    assert '1 local commits from this round' in text and 't experiment.txt' in text and 'did not make' in text

    # A new file nobody added is named, and doesn't stop the round.
    world(one())
    write('=== reply T1\nFixed\n=== summary\nDone')
    with open('new_test.py', 'w') as f:
        f.write('x\n')
    code, text = go('gather', url, dest)
    assert code == 0 and 'UNTRACKED' in text and 'new_test.py' in text
    # From a subfolder too, and without empty or ignored folders.
    os.makedirs('sub/cache')
    os.makedirs('empty')
    with open('sub/cache/.gitignore', 'w') as f:
        f.write('*\n')
    os.chdir('sub')
    code, text = go('gather', url, dest)
    os.chdir('..')
    assert 'part of the change? new_test.py\n' in text, text
    code, text = go('check', state, draft)
    assert code == 0 and '?? new_test.py' in text
    os.remove('new_test.py')

    # After a rewrite or migration from timestamp holds, ask again before pushing or posting.
    world(one())
    with patch.dict(os.environ, GIT_AUTHOR_DATE='2026-01-01T00:00:00Z'):
        commit('wip.txt', 'wip\n')
    go('gather', url, dest)
    legacy = {**rnd.load(state), 'held': ['2026-01-01T00:00:00Z'], 'declined': True}
    left = rnd.unpushed(legacy, fixed)
    assert left[0][1] and not rnd.all_held(legacy, left)
    go('hold', state)
    g('commit', '-q', '--amend', '-m', 'wip, reworded')
    assert 'ask first' in go('check', state, draft)[1] and '1 local commits from before this round' in go('gather', url, dest)[1]
    # Nothing unpushed is posted about, old or new, until the user says no to the push.
    assert 'push first' in approved('post', state, draft)[1] and not writes
    with patch.dict(os.environ, GIT_AUTHOR_DATE='2026-01-01T00:00:00Z'):  # from the same second, but not held
        sha = commit('fix.txt', 'fix\n')
    text = go('check', state, draft)[1]
    assert text.count('ask first') == 1 and 't fix.txt\n' in text, text
    assert 'push first' in approved('post', state, draft)[1] and not writes
    assert '1 local commits from this round' in go('gather', url, dest)[1]
    # From another branch, hold would forget what is held.
    for away in (['base-work'], ['--detach', 'fix/a']):
        g('switch', '-q', *away)
        assert 'this is not fix/a' in exits(go, 'hold', state)
    g('switch', '-q', 'fix/a')
    assert go('hold', state) == (0, 'Held back: 2 commits\n')
    text = go('gather', url, dest)[1]
    assert '2 local commits from before this round' in text and 'local commits from this round' not in text
    # After the no, the draft can't name a commit nobody sees, and check says so too. A newer commit needs its own answer.
    for named in (f'=== reply T1\nFixed in {sha[:7].upper()}\n=== summary\nDone', f'=== reply T1\nFixed\n=== summary\nDone in {sha}',
                  f'=== reply T1\nLater\n=== summary\nDone\n=== description\nFixed in {sha[:7]}'):
        write(named)
        for command in ('check', 'post'):
            code, text = approved(command, state, draft)
            assert code == 1 and 'names commits that are not on the PR' in text and 't fix.txt' in text and not writes, text
    write('=== reply T1\nLater\n=== summary\nDone')
    commit('more.txt', 'x\n')
    assert 'push first' in approved('post', state, draft)[1] and not writes
    g('reset', '-q', '--hard', 'HEAD~1')
    comments.append({'id': 9, 'user': {'login': 'gate[bot]', 'type': 'Bot'}, 'body': 'hi', 'created_at': '2026-12-10T00:00:00Z'})
    code, text = approved('post', state, draft)
    assert code == 0 and len(sent_reviews()) == 1 and created_on[-1] == fixed
    assert '2 commits stay local' in text and text.count('new since gather') == 1  # and no waiting for a push that won't come
    other_session = os.path.join(tmp, 'resume-hold')
    assert '2 local commits from before this round' in go('gather', url, other_session)[1]
    assert os.path.samefile(state, os.path.join(other_session, 'pr-7.json')) and rnd.load(state)['declined']
    assert os.stat(state).st_mode & 0o077 == 0 and os.stat(rnd.STATE_DIR).st_mode & 0o077 == 0
    account = pr['author']['login'] = 'other'
    another = os.path.join(tmp, 'other-account')
    assert go('gather', url, another)[0] == 0
    assert not rnd.load(os.path.join(another, 'pr-7.json'))['declined'] and rnd.load(state)['declined']
    account = pr['author']['login'] = 'me'
    write('=== summary\nFollow-up')
    assert approved('post', state, draft)[0] == 0 and len(sent_reviews()) == 2
    commit('another.txt', 'not held')
    assert '3 local commits from before this round' in go('gather', url, dest)[1]
    assert 'push first' in approved('post', state, draft)[1]

    world(one())
    go('gather', url, dest)
    write('=== reply T1\nLater\n=== summary\nDone')
    with patch.dict(os.environ, GIT_AUTHOR_DATE='2026-01-01T00:00:00Z'):
        pr['headRefOid'] = fixed
        published = commit('a.txt', 'held\n')
        go('hold', state)
        pr['headRefOid'] = published
        commit('b.txt', 'new\n')
    assert 'push first' in approved('post', state, draft)[1] and not writes

    # Nor a commit from a side branch that was merged in. What the base has is no secret.
    world(one())
    go('gather', url, dest)
    g('switch', '-qc', 'side')
    side = commit('side.txt', 'x\n')
    g('switch', '-q', 'fix/a')
    write(f'=== reply T1\nFixed in {side[:6]}\n=== summary\nDone')
    assert go('check', state, draft)[0] == 0  # too short for a commit: it can as well be a number
    write(f'=== reply T1\nFixed in {side[:7]}\n=== summary\nDone')
    assert go('check', state, draft)[0] == 1  # no push planned
    g('update-ref', 'refs/remotes/origin/replacement', side)  # a superseded PR points at the new one's commits
    assert go('check', state, draft)[0] == 0
    g('update-ref', '-d', 'refs/remotes/origin/replacement')
    was = g('rev-parse', 'refs/remotes/origin/fix/a')
    g('update-ref', 'refs/remotes/origin/fix/a', side)  # the PR's own branch, before someone else's force-push
    assert go('check', state, draft)[0] == 1
    g('update-ref', 'refs/remotes/origin/fix/a', was)
    planned = commit('planned.txt', 'planned')
    assert 'names commits that are not on the PR' in go('check', state, draft)[1]
    write(f'=== reply T1\nFixed in {planned}\n=== summary\nDone')
    assert go('check', state, draft)[0] == 0
    world(one())
    go('gather', url, dest)
    write(f'=== reply T1\nFixed in {side[:7]}\n=== summary\nDone')
    g('merge', '-q', '--no-ff', '-m', 'merge side', 'side')
    assert 'side.txt' in go('check', state, draft)[1]
    assert go('hold', state) == (0, 'Held back: 2 commits\n')
    write(f'=== reply T1\nFixed in {side[:7]}\n=== summary\nDone')
    for command in ('check', 'post'):
        code, text = approved(command, state, draft)
        assert code == 1 and 't side.txt' in text and not writes, text
    g('update-ref', 'refs/remotes/origin/main', side)
    assert go('check', state, draft)[0] == 0
    g('fetch', '-q', 'origin', '+main:refs/remotes/origin/main')
    # Nor when the review is out and only the description is left, also after someone else pushed.
    write('=== reply T1\nLater\n=== summary\nDone\n=== description\nMine')
    assert approved('post', state, draft)[0] == 1 and len(sent_reviews()) == 1
    write(f'=== reply T1\nLater\n=== summary\nDone\n=== description\nFixed in {side[:7]}')
    pr['headRefOid'] = g('-C', '../o/r', 'commit-tree', f'{head}^{{tree}}', '-p', head, '-m', 'theirs')  # not fetched yet
    g('-C', '../o/r', 'update-ref', 'refs/heads/theirs', pr['headRefOid'])
    code, text = approved('post', state, draft)
    assert code == 1 and 'NOT updated' in text and 't side.txt' in text and pr['body'] == 'Body', text

    # What is on the PR is no longer to push or to hold. GitHub shows a push late, and post waits for it.
    world(one())
    go('gather', url, dest)
    new_head = commit('fix.txt', 'fix\n')
    late.extend([new_head] + [fixed] * 5)  # visible only after the sixth wait
    write(f'=== reply T1\nFixed in {new_head}\n=== summary\nDone')
    pr['headRefOid'] = 'f' * 40  # pushed by someone else, so not here: hold still works
    assert go('hold', state) == (0, 'Held back: 1 commits\n')
    pr['headRefOid'] = fixed
    polls.clear()
    assert approved('post', state, draft)[0] == 0 and not late and created_on[-1] == pr['headRefOid'] != fixed
    assert polls == ['headRefOid'] * 6 + ['mergeable,statusCheckRollup']
    assert go('check', state, draft)[1].endswith('Commits to push:\nnone\n') and go('hold', state) == (0, 'Held back: 0 commits\n')
    odd = os.path.join(tmp, 'github.com', 'o', 'r', 'out')  # a folder path containing github.com/ is not a PR URL
    assert go('gather', odd)[0] == 0
    assert go('hold', os.path.join(odd, 'pr-7.json'))[0] == 0

    # The half-sent review is submitted by hand on GitHub: that is not a finished round, and gather lists what is left.
    world(one(), two())
    go('gather', url, dest)
    write(both)
    fail_on += ['pause']
    assert approved('post', state, draft)[0] == 6
    threads[1]['comments']['nodes'].pop()
    reviews[-1]['state'] = 'COMMENTED'
    for _ in range(2):
        code, text = approved('post', state, draft)
        assert code == 1 and 'submitted by hand' in text
    text = go('gather', url, dest)[1]
    assert 'Threads to answer (1)' in text and 'point two' in text
    write('=== reply T4\nGone\n=== summary\nDone\n')
    assert approved('post', state, draft)[0] == 0 and 'round-seen' in reviews[-1]['body']
    # Also when the user typed a text with it: a point in a review body is still open, however often I gather.
    world(one(), revs=[rev(1, 'ann', 'COMMENTED', 'body point')])
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on += ['pause']
    assert approved('post', state, draft)[0] == 6
    assert 'UNFINISHED' in go('gather', url, dest)[1]
    reviews[-1].update(state='COMMENTED', body='ok, sending these')
    for _ in range(2):
        text = go('gather', url, dest)[1]
        assert 'body point' in text and 'by hand' in text and 'NOTHING TO DO' not in text
    write('=== summary\nThe body point is next')
    assert approved('post', state, draft)[0] == 0
    text = go('gather', url, dest)[1]
    assert 'body point' not in text and 'UNFINISHED' not in text and 'NOTHING TO DO' in text

    # A definite refusal of the second reply leaves the first intact and only retries the second.
    world(one(), two())
    go('gather', url, dest)
    write(both)
    fail_on.append('denied')
    assert 'FORBIDDEN' in exits(approved, 'post', state, draft)
    assert approved('post', state, draft)[0] == 0
    assert writes == ['addPullRequestReview', 'ThreadReply', 'ThreadReply', 'manual submit']

    # A timed-out reply might be ours. Text alone never proves ownership.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('lost reply')
    assert 'timeout after reply' in exits(approved, 'post', state, draft)
    code, text = approved('post', state, draft)
    assert code == 1 and 'unconfirmed reply in T1' in text and 'text you wrote' not in text
    assert writes == ['addPullRequestReview', 'ThreadReply']

    # Text I typed into the unsent review on GitHub is never deleted.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on += ['pause']
    assert approved('post', state, draft)[0] == 6
    threads[0]['comments']['nodes'].append(say(60, 'me', 'typed on GitHub', reviews[-1]['id']))
    code, text = approved('post', state, draft)
    assert code == 1 and 'typed on GitHub' in text and 'deletePullRequestReview' not in writes
    threads[0]['comments']['nodes'].pop()
    pending = threads[0]['comments']['nodes'][-1]
    threads.append(thread('T2', [say(8, 'ann', 'other'), {**pending, 'id': 'handwritten'}]))
    assert approved('post', state, draft)[0] == 1 and 'deletePullRequestReview' not in writes
    threads.pop()
    for edit in ('edited by hand', '    Fixed'):
        pending['body'] = edit
        assert approved('post', state, draft)[0] == 1 and 'deletePullRequestReview' not in writes
    pending['body'] = 'Fixed'
    assert approved('post', state, draft)[0] == 0

    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('correction')
    code, text = approved('post', state, draft)
    assert code == 1 and 'left pending' in text and writes == ['addPullRequestReview', 'ThreadReply']
    text = go('gather', url, dest)[1]
    assert 'Correction during posting' in text and 'Run check and post again with' in text
    for command in ('check', 'post'):  # gather has seen the correction, but the staged reply has not
        code, text = approved(command, state, draft) if command == 'post' else go('check', state, draft)
        assert code == 1 and 'changed after its reply was staged' in text and 'discard' in text
    reviews.pop()
    threads[0]['comments']['nodes'] = [c for c in threads[0]['comments']['nodes'] if c['author']['login'] != 'me']
    go('discard', state)
    go('gather', url, dest)
    assert approved('post', state, draft)[0] == 0

    for change in ('close', 'force push'):
        world(one())
        go('gather', url, dest)
        fail_on.append(change)
        code, text = approved('post', state, draft)
        assert code == 1 and 'PR closed or head changed' in text and writes == ['addPullRequestReview', 'ThreadReply']

    for change in ('extra', 'missing', 'edited reply', 'pending body'):
        world(one())
        go('gather', url, dest)
        fail_on.append(change)
        code, text = approved('post', state, draft)
        assert code == 1 and 'Nothing submitted' in text and writes == ['addPullRequestReview', 'ThreadReply'], text
        assert reviews[-1]['state'] == 'PENDING'
    world(revs=[rev(1, 'ann', 'COMMENTED', 'question')])
    go('gather', url, dest)
    write('=== summary\nNo inline replies')
    fail_on.append('extra')
    assert approved('post', state, draft)[0] == 1 and writes == ['addPullRequestReview']

    # The thread is still there, but the reviewer withdrew a follow-up.
    world(one(), two())
    threads[0]['comments']['nodes'].append(say(7, 'ann', 'Also fix three'))
    go('gather', url, dest)
    threads[0]['comments']['nodes'].pop()
    write(both)
    for command in ('check', 'post'):
        code, text = approved(command, state, draft)
        assert code == 1 and 'comment in T1 was deleted' in text and not writes

    # Only an explicitly skipped, unchanged bot status can stand in for a reply.
    quota = say(1, 'gate', 'Rate limit reached, retry later')
    quota['author']['type'] = 'Bot'
    skip = '=== summary\nNo action\n=== log\n{"thread_id":"T1","category":"status","decision":"skipped","reason":"quota"}'
    world(thread('T1', [quota]))
    go('gather', url, dest)
    write(skip)
    assert go('check', state, draft)[0] == 0
    # It needs a reason, a thread on the work list, and no reply to the same thread.
    row = {'thread_id': 'T1', 'category': 'status', 'decision': 'skipped', 'reason': 'quota'}
    threads.append(thread('T3', [quota], resolved=True))
    go('gather', url, dest)
    for change, reply in (({'reason': ' '}, ''), ({'reason': None}, ''), ({'thread_id': 'T3'}, '=== reply T1\nNoted\n'), ({}, '=== reply T1\nNoted\n')):
        write(f'{reply}=== summary\nNo action\n=== log\n{json.dumps({**row, **change})}')
        assert 'invalid status skip' in go('check', state, draft)[1], change
    threads.pop()
    go('gather', url, dest)
    for other in ({**row, 'decision': 'applied'}, {**row, 'category': 'bug'}):  # not a status skip, so the reply is missing
        write(f'=== summary\nNo action\n=== log\n{json.dumps(other)}')
        assert 'no reply drafted for T1' in go('check', state, draft)[1]
    write(f'=== summary\nNo action\n=== log\n{json.dumps(row)}\n{json.dumps(row)}')
    assert 'invalid status skip' in go('check', state, draft)[1]  # twice
    write(skip)
    # Once the review is staged, the bot may change its status: that is for the next round.
    fail_on.append('pause')
    assert approved('post', state, draft)[0] == 6
    quota['body'] = 'Review finished: fix the crash'
    go('gather', url, dest)
    code, text = go('check', state, draft)
    assert code == 0 and 'T1 has no reply in the staged review' in text
    reviews.clear()
    writes.clear()
    quota['body'] = 'Rate limit reached, retry later'
    go('discard', state)
    go('gather', url, dest)
    quota['body'] = 'Review pending'
    assert 'invalid status skip' in approved('post', state, draft)[1] and not writes
    for item in (say(2, 'ann', 'Review pending'), {**quota, 'body': 'Review pending. Fix the crash'}):
        world(thread('T1', [item]))
        go('gather', url, dest)
        assert 'no reply drafted for T1' in go('check', state, draft)[1]

    # A cleared review and a deleted issue comment disappear from the live set entirely.
    world(revs=[rev(1, 'ann', 'COMMENTED', 'please fix')])
    comments.append({'id': 1, 'user': {'login': 'ann'}, 'body': 'another point', 'created_at': reviews[0]['submitted_at']})
    go('gather', url, dest)
    reviews[0]['body'] = ''
    comments.clear()
    write('=== summary\nBoth fixed')
    for command in ('check', 'post'):
        code, text = approved(command, state, draft)
        assert code == 1 and 'review-1 was deleted' in text and 'comment-1 was deleted' in text and not writes

    # A thread deleted on GitHub is caught before anything is written.
    world(one(), two())
    go('gather', url, dest)
    write(both)
    del threads[0]
    code, text = go('check', state, draft)
    assert code == 1 and 'T1 is gone from GitHub' in text
    write('=== reply T4\nGone\n=== summary\nDone\n')
    text = go('check', state, draft)[1]
    assert 'T1 is gone from GitHub' in text and 'no reply drafted' not in text

    # Bind the displayed approval to the bytes parsed, even across separate CLI invocations.
    world(one())
    go('gather', url, dest)
    original = '=== reply T1\nApproved\n=== summary\nDone'
    write(original)
    code, text = go('check', state, draft)
    digest = text.split('Approval token: ')[1].splitlines()[0]
    assert code == 0 and digest.startswith(fixed + ':')
    saved = rnd.load(state)
    for field, value in (('repo', 'other/r'), ('n', 8), ('me', 'other')):
        other = os.path.join(tmp, 'other.json')
        rnd.save(other, {**saved, field: value})
        assert 'changed since approval' in exits(go, 'post', other, draft, digest) and not writes
    assert 'requires' in exits(go, 'post', state, draft)
    for changed in (original.replace('Approved', 'Changed'), original + '\n', original.replace('Done', 'Different')):
        write(changed)
        assert 'changed since approval' in exits(go, 'post', state, draft, digest) and not writes

    write(original)
    moved = commit('move.txt', 'next head')
    pr['headRefOid'] = moved
    code, output = go('post', state, draft, digest)
    assert code == 1 and 'differs from the approved commit' in output and not writes

    # Check against a planned push, then against the published SHA when the same work is held.
    world(revs=[rev(1, 'ann', 'COMMENTED', 'first')])
    go('gather', url, dest)
    write('=== summary\nThanks')
    planned = commit('ahead.txt', 'planned')
    assert f'Approval token: {planned}:' in go('check', state, draft)[1]
    go('hold', state)
    token = go('check', state, draft)[1].split('Approval token: ')[1].splitlines()[0]
    assert token.startswith(fixed + ':')
    assert go('post', state, draft, token)[0] == 6
    reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
    assert go('post', state, draft, token)[0] == 0
    reviews.append(rev(2, 'ann', 'COMMENTED', 'next round'))
    later = os.path.join(tmp, 'next-session')
    assert 'next round' in go('gather', url, later)[1]
    next_state = os.path.join(later, 'pr-7.json')
    before = open(next_state, 'rb').read()
    assert 'changed since approval' in exits(go, 'post', state, draft, token)
    assert writes == ['addPullRequestReview'] and open(next_state, 'rb').read() == before

    # A local edit while polling cannot add a description or change the approved replies.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.extend(['edit draft', 'pause'])
    polls.clear()
    assert approved('post', state, draft)[0] == 6 and not fail_on
    assert polls == ['headRefOid'] and reviews[-1]['state'] == 'PENDING'
    assert threads[0]['comments']['nodes'][-1]['body'] == 'Fixed' and rnd.load(state)['text']['review_body'].startswith('Done\n') and pr['body'] == 'Body'

    # The description fails and is then edited on GitHub: after a new gather only the description is left, not a second review.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nMine')
    account = 'other'
    assert 'account changed' in exits(go, 'hold', state)
    for command in ('check', 'post'):
        assert 'account changed' in exits(approved, command, state, draft) and not writes
    account = 'me'
    code, text = approved('post', state, draft)
    assert code == 1 and 'NOT updated' in text and 'manually' in text and not rnd.load(state)['done']
    account = 'other'
    assert 'account changed' in exits(approved, 'post', state, draft) and 'description' not in writes
    account = 'me'
    assert 'has no reply' not in go('check', state, draft)[1]
    pr['body'] = 'Edited by a bot'
    assert 'run gather again' in approved('post', state, draft)[1]
    text = go('gather', url, os.path.join(tmp, 'resume-description'))[1]
    assert 'UNFINISHED' in text and 'NOTHING TO DO' not in text and 'word for word' in text and '\n> Done\n' in text
    write('=== summary\nThe description\n=== description\nMine')
    assert 'since this edit was drafted' in go('check', state, draft)[1]
    write('=== summary\nThe description\n=== description\nMine, redone')
    code, text = go('check', state, draft)
    assert code == 0 and f"another review after {sent_reviews()[0]['html_url']}" in text
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nMine, redone')
    assert 'another review' not in go('check', state, draft)[1]
    # A thread opened since then is not answered by that review, and is named.
    threads.append(two())
    go('gather', url, dest)
    code, text = go('check', state, draft)
    assert code == 0 and 'already out' in text and 'T4 has feedback' in text and 'T1 has' not in text, text
    write('=== summary\nDone, really\n=== description\nMine, redone')
    assert 'no reply drafted for T4' in approved('post', state, draft)[1]  # another summary makes it a new round
    write('=== summary\nDone\n=== description\nMine, redone')
    assert approved('post', state, draft)[0] == 1 and pr['body'] == 'Edited by a bot'
    pr['body'] = 'Mine, redone'
    code, text = approved('post', state, draft)
    assert code == 0 and 'T4 has feedback' in text and len(sent_reviews()) == 1 and pr['body'] == 'Mine, redone'
    # With a new point to answer it is a new round. Without a gather it is not, and check says so like post.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nMine')
    approved('post', state, draft)
    write('=== reply T1\nFixed\n=== summary\nOther')
    for command in ('check', 'post'):
        code, text = approved(command, state, draft)
        assert code == 1 and 'already posted' in text and len(sent_reviews()) == 1
    threads[0]['comments']['nodes'].append(say(61, 'ann', 'not quite'))
    go('gather', url, dest)
    write('=== reply T1\nNow it is\n=== summary\nSecond')
    code, text = approved('post', state, draft)
    assert code == 0 and len(sent_reviews()) == 2, text

    # The id of the new review is lost: the round is not over.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on += ['lost id']
    exits(approved, 'post', state, draft)
    assert 'UNFINISHED' in go('gather', url, dest)[1]
    # The same PR number in another repository: its unfinished round is kept, a finished one is ignored.
    with open(state) as f:
        kept = f.read()
    rnd.save(state, {**rnd.load(state), 'repo': 'o/other'})
    assert 'unfinished round of o/other#7' in exits(go, 'gather', url, dest) and rnd.load(state)['repo'] == 'o/other'
    rnd.save(state, {**rnd.load(state), 'done': True})
    assert 'UNFINISHED' not in go('gather', url, dest)[1] and rnd.load(state)['repo'] == 'o/r'
    rnd.save(state, {**json.loads(kept), 'repo': 'O/R'})
    assert 'UNFINISHED' in go('gather', url, dest)[1]

    # While preflight is running, switch branches without changing SHA, or move HEAD on the same branch.
    for change in (lambda _: g('switch', '-qc', 'during-check'), lambda _: commit('during.txt', 'new')):
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone')
        output = io.StringIO()
        with patch.object(rnd, 'require_account', side_effect=change):
            error = exits(go, 'check', state, draft, buf=output)
        assert 'branch or HEAD changed' in error and 'Checked SHA:' not in output.getvalue()

    # Another branch, or a head this branch doesn't have: pushing is not the answer.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    g('switch', '-q', 'base-work')
    assert 'this is not fix/a' in go('check', state, draft)[1]
    theirs = commit('theirs.txt', 'x\n')
    g('switch', '-q', 'fix/a')
    pr['headRefOid'] = theirs
    for command in ('check', 'post'):
        code, text = approved(command, state, draft)
        assert code == 1 and 'someone else pushed' in text and '--force-with-lease' in text and 'push first' not in text and not writes
    pr['headRefOid'] = 'f' * 40  # never fetched
    assert 'someone else pushed' in approved('post', state, draft)[1] and not writes

    # A file name git would escape is still in the diff.
    world(thread('T1', [say(1, 'ann', 'x')], path='café.txt', line=1))
    local = commit('café.txt', 'x\n')
    assert "not in this PR's diff" in go('gather', url, dest)[1]
    pr['headRefOid'] = local
    assert "not in this PR's diff" not in go('gather', url, dest)[1]

    # Extra guards: deleted file excerpt, fresh context append, boundary timestamps, loose comment as work,
    # non-author duplicate text, already-matching description, missing fetched head, and new review-fix regressions.
    world(revs=[rev(1, 'ann', 'COMMENTED', 'at mark', at='2026-12-05T00:00:00Z'), seen(2, 'me', '2026-12-05')])
    text = go('gather', url, dest)[1]
    assert 'at mark' not in text and 'NOTHING TO DO' in text
    reviews.append(rev(3, 'ann', 'COMMENTED', 'after mark', at='2026-12-06T00:00:00Z'))
    reviews[-1]['lastEditedAt'] = '2026-12-02T00:00:00Z'  # edited before submission
    text = go('gather', url, dest)[1]
    assert 'NOTHING TO DO' not in text and 'after mark' in text
    gone = thread('T1', [{**say(1, 'ann', 'x'), 'diffHunk': '+old code'}], path='deleted.txt', line=None)
    assert '+old code' in rnd.excerpt(gone, fixed)
    paged = commit('paged.txt', 'a\fb\x1dc\nmarked\nlast\n')
    assert rnd.excerpt(thread('T1', [say(1, 'ann', 'x')], path='paged.txt', line=2), paged).endswith('    2> marked\n    3  last')
    g('reset', '-q', '--hard', 'HEAD~1')
    assert 'file is gone' in rnd.excerpt(thread('T1', [say(1, 'ann', 'x')], path='deleted.txt', line=1), fixed)
    with open(ctx, 'w') as f:
        f.write('## Intent\n\nno discussion heading yet\n')
    go('gather', url, dest)
    assert '## PR discussion' in open(ctx).read()
    pr['headRefOid'] = 'e' * 40
    assert 'was not in the fetch' in exits(go, 'gather', url, dest)
    pr['headRefOid'] = fixed

    world(thread('T1', [say(1, 'ann', 'same text')]))
    go('gather', url, dest)
    write('=== reply T1\nsame text\n=== summary\nDone\n=== description\nAlready set')
    pr['body'] = 'Already set'
    assert go('check', state, draft)[0] == 0

    # A late comment and an edit in the same second are new; unchanged feedback isn't.
    world(revs=[rev(1, 'ann', 'COMMENTED', 'unchanged')])
    comments.append({'id': 9, 'user': {'login': 'bo'}, 'body': 'before', 'created_at': reviews[0]['submitted_at']})
    go('gather', url, dest)
    comments.append({**comments[0], 'id': 10, 'body': 'late comment'})
    comments[0]['body'] = 'new wording'
    write('=== summary\nDone')
    assert approved('post', state, draft)[0] == 0
    text = go('gather', url, dest)[1]
    assert 'late comment' in text and 'new wording' in text and 'unchanged' not in text
    assert approved('post', state, draft)[0] == 0 and 'NOTHING TO DO' in go('gather', url, dest)[1]

    # Gathering again cannot silently acknowledge feedback that arrived after preparation.
    world(revs=[rev(1, 'ann', 'COMMENTED', 'original point')])
    go('gather', url, dest)
    fail_on.append('pause')
    assert approved('post', state, draft)[0] == 6
    prepared = rnd.load(state)['text']['review_body']
    comments.append({'id': 88, 'user': {'login': 'bo'}, 'body': 'late blocker', 'created_at': '2026-12-10T00:00:00Z'})
    assert 'late blocker' in go('gather', url, dest)[1]
    assert approved('post', state, draft)[0] == 0 and reviews[-1]['body'] == prepared
    assert 'late blocker' in go('gather', url, dest)[1]

    # The hidden line names only comments from the PR's last update on, however many came before. It has to fit in a review body.
    world()
    pr['updatedAt'] = '2026-12-03T00:00:00Z'
    comments.extend({'id': i, 'user': {'login': 'bo'}, 'body': f'page {i}', 'created_at': f'2026-12-0{i}T00:00:00Z'} for i in (1, 2, 3, 4))
    go('gather', url, dest)
    assert rnd.re.findall(r'comment-(\d)-', rnd.load(state)['marker']) == ['3', '4']
    del pr['updatedAt']

    # A comment changes after its page was read but before a newer page advanced the checkpoint.
    world()
    pr['updatedAt'] = '2026-12-02T00:00:00Z'
    comments.extend({'id': i, 'user': {'login': 'bo'}, 'body': f'page {i}', 'created_at': f'2026-12-0{i}T00:00:00Z'} for i in (2, 4))
    go('gather', url, dest)
    comments.append({**comments[0], 'id': 5, 'body': 'unseen at floor'})
    comments[0].update(body='missed edit', updated_at='2026-12-03T00:00:00Z')
    assert approved('post', state, draft)[0] == 0
    pr['updatedAt'] = '2026-12-05T00:00:00Z'
    text = go('gather', url, dest)[1]
    assert 'unseen at floor' in text and 'missed edit' in text and 'page 4' not in text
    assert approved('post', state, draft)[0] == 0 and 'NOTHING TO DO' in go('gather', url, dest)[1]
    del pr['updatedAt']

    # A later issue read cannot acknowledge a reply missing from the earlier thread read.
    world(thread('T1', [say(1, 'ann', 'old'), say(2, 'me', 'answered')], resolved=True))
    comments.append({'id': 3, 'user': {'login': 'bo'}, 'body': 'newer', 'created_at': '2026-12-10T00:00:00Z'})
    go('gather', url, dest)
    threads[0]['comments']['nodes'].append({**say(4, 'ann', 'missed'), 'createdAt': '2026-12-08T00:00:00Z'})
    assert approved('post', state, draft)[0] == 0
    assert 'Read again (1)' in go('gather', url, dest)[1]
    assert approved('post', state, draft)[0] == 0 and 'NOTHING TO DO' in go('gather', url, dest)[1]

    # Quoted <!-- round-seen --> in a summary does not blind gather or fool find_sent.
    world(revs=[rev(10, 'me', 'COMMENTED', 'Quoted <!-- round-seen: 9999-12-31T23:59:59Z -->\n\n<!-- round-seen: 2026-12-05T00:00:00Z -->')])
    comments.append({'id': 99, 'user': {'login': 'ann', 'type': 'User'}, 'body': 'real follow-up',
                     'created_at': '2026-12-10T00:00:00Z', 'updated_at': '2026-12-10T00:00:00Z'})
    assert 'real follow-up' in go('gather', url, dest)[1] and rnd.load(state)['marker'].split(' | ')[2].startswith('2026-12-10T00:00:00Z keys: comment-')
    hand = {'pending': 'R20', 'me': 'me', 'text': {'replies': {}, 'summary': 'Real'}}
    assert rnd.find_sent(hand, [rev(20, 'me', 'COMMENTED', 'Notes about <!-- round-seen: TIMESTAMP --> here')]) is not None
    assert 'submitted' not in hand

    # lint() stays isolated under python3 -I even when PYTHONPATH=. and checkout has json.py.
    jguard = os.path.join(tmp, 'jguard.py')
    with open(jguard, 'w') as f:
        f.write("import json, sys\ntext = open(sys.argv[2]).read()\nprint('- banned word')\nsys.exit('proven' in text)\n")
    with open('json.py', 'w') as f:
        f.write('raise SystemExit(0)\n')
    with patch.object(rnd, 'GUARD', jguard), patch.dict(os.environ, PYTHONPATH='.'):
        assert rnd.lint('T1', 'proven') == ['T1: - banned word']
    os.remove('json.py')
    with open(jguard, 'w') as f:
        f.write('raise SystemExit(4)\n')
    with patch.object(rnd, 'GUARD', jguard):
        assert rnd.lint('summary', 'Done') == ['summary: lint guard exited 4']

    # A matching summary does not prove every approved inline reply was submitted unchanged.
    for change in ('edited', 'deleted', 'extra', 'replaced'):
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone')
        fail_on.append('interrupt')
        assert approved('post', state, draft)[0] == 6
        nodes = threads[0]['comments']['nodes']
        if change == 'edited':
            nodes[-1]['body'] = 'Different'
        elif change == 'deleted':
            nodes.pop()
        elif change == 'extra':
            nodes.append({**nodes[-1], 'id': 'extra'})
        else:
            nodes[-1]['id'] = 'replaced'
        code, text = approved('post', state, draft)
        assert code == 1 and 'differ in T1' in text and not rnd.load(state)['done']
        assert writes == ['addPullRequestReview', 'ThreadReply', 'manual submit']

    # The author submitted, but the list omits the review. Never start over on an unknown outcome.
    world(revs=[rev(1, 'ann', 'COMMENTED', 'please explain')])
    go('gather', url, dest)
    write('=== summary\nExplanation')
    fail_on.append('interrupt')
    assert approved('post', state, draft)[0] == 6
    fail_on.extend(['omit', 'unknown'])
    assert 'Cannot reconcile' in exits(approved, 'post', state, draft) and rnd.load(state)['pending']
    fail_on.remove('unknown')
    assert approved('post', state, draft)[0] == 0 and writes == ['addPullRequestReview', 'manual submit']

    # check recognizes a pending review whose submit answer was lost (read-only) and flags one submitted by hand,
    # and routes new comments to notes once the review is already out.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nNew desc')
    fail_on += ['interrupt']
    assert approved('post', state, draft)[0] == 6
    before_check = rnd.load(state)
    comments.append({'id': 77, 'user': {'login': 'ci[bot]', 'type': 'Bot'}, 'body': 'CI started', 'created_at': '2026-12-10T00:00:00Z'})
    code, text = go('check', state, draft)
    assert code == 0 and 'already out' in text and 'note: new since gather, @ci' in text
    assert {**rnd.load(state), 'drafted_on': {}} == before_check  # check records only which description the draft was written on
    fail_on.append('pending once')  # only the final check sees the submission
    assert approved('post', state, draft)[0] == 1 and writes == ['addPullRequestReview', 'ThreadReply', 'manual submit']
    pr['body'] = 'New desc'
    assert approved('post', state, draft)[0] == 0 and len(writes) == 3
    assert rnd.load(state)['submitted']['url'] == reviews[-1]['html_url'] and not rnd.load(state)['pending']
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on += ['pause']
    assert approved('post', state, draft)[0] == 6
    reviews[-1].update(state='COMMENTED', body='sent by hand')
    code, text = go('check', state, draft)
    assert code == 1 and 'submitted by hand' in text and 'already ends' not in text and 'new since gather' not in text
    write('=== reply T1\nOther\n=== summary\nDone')
    assert 'other replies' not in go('check', state, draft)[1]  # it is not pending any more

    # A refused creation is definite: nothing is in flight, and the same approval works once access is back.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('refused')
    assert 'GitHub rejected the write' in exits(approved, 'post', state, draft)
    assert not rnd.load(state).get('creating') and 'UNFINISHED' not in go('gather', url, dest)[1]
    assert approved('post', state, draft)[0] == 0 and len(sent_reviews()) == 1

    # A staged draft can't change under its review: check says so before anyone approves it. The approval survives a gather.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    token = go('check', state, draft)[1].split('Approval token: ')[1].splitlines()[0]
    assert go('post', state, draft, token)[0] == 6
    go('gather', url, dest)
    assert go('post', state, draft, token)[0] == 6 and writes == ['addPullRequestReview', 'ThreadReply']
    write('=== reply T1\nReworded\n=== summary\nDone')
    code, text = go('check', state, draft)
    assert code == 1 and 'other replies or another summary' in text and 'discard' in text
    write('=== reply T1\nFixed\n=== summary\nDone')
    # The author discards it on GitHub. Only then does discard forget it, and a new round and approval can start.
    assert 'still on GitHub' in exits(go, 'discard', state) and 'not submitted' in exits(go, 'accept', state)
    gone = reviews.pop()
    threads[0]['comments']['nodes'].pop()
    for command in (['check', state, draft], ['gather', url, dest]):
        assert f'discard {os.path.realpath(state)}' in exits(go, *command)
    reviews.append(gone)
    fail_on += ['omit', 'unknown']
    assert 'Cannot reconcile' in exits(go, 'discard', state) and rnd.load(state)['pending']  # no answer is not a deletion
    fail_on.clear()
    reviews.pop()
    assert go('discard', state)[0] == 0
    assert 'no round' in exits(go, 'post', state, draft, token) and 'no pending review' in exits(go, 'discard', state)
    assert 'UNFINISHED' not in go('gather', url, dest)[1] and approved('post', state, draft)[0] == 0 and len(sent_reviews()) == 1
    # The same after a lost creation answer: discard waits until no unsent review is left.
    world(one())
    go('gather', url, dest)
    fail_on.append('lost id')
    exits(approved, 'post', state, draft)
    assert 'still on GitHub' in exits(go, 'discard', state)
    reviews.pop()
    assert go('discard', state)[0] == 0 and 'UNFINISHED' not in go('gather', url, dest)[1]

    # The author submits other text and keeps it: accept finishes the round without a second review, before or after gather.
    # What is out is not linted again, and a review submitted without a summary can be accepted too.
    # The published text can be anything, also text no draft could hold.
    for late_gather in (False, True):
        for published in ('Mine, proven', '', 'Mine\n```\nunclosed', 'Mine\n=== log\nabove'):
            world(one())
            go('gather', url, dest)
            assert 'no review' in exits(go, 'accept', state)
            write('=== reply T1\nFixed\n=== summary\nDone')
            fail_on.append('pause')
            assert approved('post', state, draft)[0] == 6
            reviews[-1].update(state='COMMENTED', body=published)
            threads[0]['comments']['nodes'][-1]['body'] = 'Reworded'
            assert 'run accept' in approved('post', state, draft)[1]
            if late_gather:
                assert 'run accept' in go('gather', url, dest)[1] and 'already out, submitted by hand' in go('check', state, draft)[1]
            code, text = go('accept', state)
            assert code == 0 and text.endswith('\n> (accepted)\n') and 'with 1 replies' in text and '\n<!-- round-seen:' in text
            write('=== summary\n(accepted)\n=== log\n{"title": "accepted"}')
            pr['state'] = 'MERGED'  # the log can still be finished
            code, text = go('check', state, draft)
            assert code == 0 and 'merged now' in text
            code, text = approved('post', state, draft)
            assert code == 0 and rnd.load(state)['done'] and writes == ['addPullRequestReview', 'ThreadReply'], text
            assert json.loads(open(log).readlines()[-1])['title'] == 'accepted'
            with open(log, 'w') as f:  # the fake reuses review URLs, which key the log. Other skills write rows without decision_id
                f.write('[]\n{"mode": "ship"}')

    # With the checkpoint line added back, the next round starts after this one. A reply the author removed is named each time.
    world(one(), two(), revs=[rev(1, 'ann', 'COMMENTED', 'add a test too')])
    go('gather', url, dest)
    write(both)
    fail_on.append('pause')
    assert approved('post', state, draft)[0] == 6
    reviews[-1].update(state='COMMENTED', body='Mine')
    threads[1]['comments']['nodes'].pop()
    threads[0]['comments']['nodes'].append(say(70, 'me', 'from another review', 1))
    fail_on.append('omit')  # the review list lags, but the review itself can be read
    text = go('accept', state)[1]
    fail_on.clear()
    assert 'T4 has feedback' in text and 'T1 has feedback' not in text
    assert rnd.load(state)['submitted']['text']['replies'] == {'T1': 'Fixed'}
    threads[0]['comments']['nodes'].pop()
    reviews[-1]['body'] += '\n\n' + next(line for line in text.splitlines() if line.startswith('<!-- round-seen:'))
    write('=== summary\n(accepted)')
    assert 'T4 has feedback' in go('check', state, draft)[1]
    code, text = approved('post', state, draft)
    assert code == 0 and 'T4 has feedback' in text
    text = go('gather', url, dest)[1]
    assert 'add a test too' not in text and 'Threads to answer (1)' in text

    # A thread that got a follow-up after the accepted reply still needs an answer, and accept says so.
    for finished_first in (False, True):
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nMine')
        fail_on += [] if finished_first else ['pause']
        approved('post', state, draft)
        reviews[-1].update(state='COMMENTED', body='Mine')
        threads[0]['comments']['nodes'].append(say(71, 'ann', 'not quite', 2))
        go('gather', url, dest)
        text = go('accept', state)[1]
        assert 'T1 has feedback' in text and '\n<!-- round-seen:' in text and not rnd.load(state)['by_hand']
        # Its placeholder is never the summary of a new review.
        text = go('gather', url, dest)[1]
        assert '\n> (accepted)\n> === description\n> Mine\n' in text and '> Done' not in text
        write('=== reply T1\nNow it is\n=== summary\n(accepted)')
        assert 'write a real summary' in go('check', state, draft)[1]

    # GitHub created the review but the answer was lost, and the author finished it by hand.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('lost id')
    exits(approved, 'post', state, draft)
    assert 'run accept' not in go('check', state, draft)[1]  # not submitted yet
    reviews.insert(0, rev(31, 'ann', 'APPROVED'))
    reviews[-1].update(state='COMMENTED', body='Mine')
    for _ in range(2):
        code, text = go('check', state, draft)
        assert code == 1 and 'run accept' in text  # else post would stage a second review
        text = go('gather', url, dest)[1]
        assert 'run accept' in text and 'not sent yet' not in text
    reviews.append(rev(30, 'me', 'COMMENTED', 'another'))
    assert 'cannot tell which' in exits(go, 'accept', state)
    reviews.pop()
    assert go('accept', state)[0] == 0 and rnd.load(state)['submitted']['url'] == reviews[-1]['html_url']
    write('=== summary\n(accepted)')
    assert approved('post', state, draft)[0] == 0 and writes == ['addPullRequestReview']

    # While a round waits for its description, the author edits or deletes a sent reply: a new round can still answer, and
    # accept can still finish the old one.
    for change in ('edited', 'deleted'):
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nMine')
        assert approved('post', state, draft)[0] == 1
        nodes = threads[0]['comments']['nodes']
        if change == 'edited':
            nodes[-1]['body'] = 'Different'
        else:
            nodes.pop()
        assert 'run accept' in approved('post', state, draft)[1]
        before_accept = rnd.load(state)
        code, text = go('accept', state)
        assert code == 0 and 'round-seen' not in text  # its checkpoint line is still there
        write('=== summary\n(accepted)')
        assert approved('post', state, draft)[0] == 0
        rnd.save(state, before_accept)
        threads.append(two())
        go('gather', url, dest)
        write('=== reply T4\nGone\n=== summary\nMore' + ('\n=== reply T1\nFixed again' if change == 'deleted' else ''))
        assert approved('post', state, draft)[0] == 0 and len(sent_reviews()) == 2
        open(log, 'w').close()

    # A second review was staged after the one submitted by hand, but the author wants only the first. Also once merged.
    for merged in (False, True):
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone')
        fail_on.append('pause')
        approved('post', state, draft)
        reviews[-1].update(state='COMMENTED', body='Mine')
        first_url = reviews[-1]['html_url']
        go('gather', url, dest)
        saved = rnd.load(state)
        rnd.save(state, {**saved, 'by_hand': {'older': {}, **saved['by_hand']}})  # accept takes the last one
        write('=== summary\nMore')
        assert 'keep only that one, run accept' in go('check', state, draft)[1]
        fail_on.append('pause')
        code, text = approved('post', state, draft)
        assert code == 6 and 'run accept' not in text  # now it takes a discard first
        assert 'then run discard and accept' in exits(go, 'accept', state)
        reviews.pop()
        pr['state'] = 'MERGED' if merged else 'OPEN'
        assert 'run accept to keep' in go('discard', state)[1]
        code, text = go('accept', state)  # with the checkpoint line and the log of the first, not of the second
        assert code == 0 and rnd.load(state)['submitted']['url'] == first_url and '\n<!-- round-seen:' in text and text.endswith('> (accepted)\n')
        write('=== summary\n(accepted)')
        assert approved('post', state, draft)[0] == 0 and rnd.load(state)['done']

    # The answer to creation was lost and nothing reached GitHub: the next review covers what gather listed since.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('lost id')
    exits(approved, 'post', state, draft)
    reviews.pop()
    comments.append({'id': 9, 'user': {'login': 'bo', 'type': 'User'}, 'body': 'what about four?', 'created_at': '2026-12-01T00:00:00Z'})
    assert 'what about four?' in go('gather', url, dest)[1]
    assert approved('post', state, draft)[0] == 0
    comments.append({'id': 10, 'user': {'login': 'bo', 'type': 'User'}, 'body': 'and five?', 'created_at': '2026-12-31T00:00:00Z'})
    text = go('gather', url, dest)[1].partition('since your last round')[2].partition('## Waiting')[0]
    assert 'and five?' in text and 'what about four?' not in text

    # The log is written before the description wait. A decision corrected or added after that is not dropped.
    world(one())
    open(log, 'w').close()
    go('gather', url, dest)
    plan = '=== reply T1\nFixed\n=== summary\nDone\n'
    write(plan + '=== description\nMine\n=== log\n{"title": "a"}')
    assert approved('post', state, draft)[0] == 1 and len(open(log).readlines()) == 1
    write(plan + '=== log\n{"title": "b"}')
    assert 'Log conflict' in approved('post', state, draft)[1]
    write(plan + '=== log\n{"title": "a"}\n{"title": "c"}')
    assert approved('post', state, draft)[0] == 0 and [json.loads(x)['title'] for x in open(log)] == ['a', 'c']
    open(log, 'w').close()

    # A new session without the draft file finishes with what gather prints, at each stop.
    def printed():
        lines = go('gather', url, dest)[1].partition('UNFINISHED')[2].split('\n')
        lines = lines[next(i for i, x in enumerate(lines) if x.startswith('> ===')):]
        return '\n'.join(x[2:] for x in lines[:next(i for i, x in enumerate(lines) if not x.startswith('>'))])
    full = plan + '=== description\nMine\n=== log\n{"title": "a"}'
    for stop in ('staged', 'lost reply', 'submitted', 'described', 'accepted'):
        world(one())
        go('gather', url, dest)
        write(full)
        fail_on += {'staged': ['pause'], 'submitted': ['interrupt'], 'accepted': ['pause']}.get(stop, [])
        if stop == 'lost reply':
            fail_on[:] = ['denied']
            threads[0]['id'] = 'T4'
            go('gather', url, dest)
            write(full.replace('T1', 'T4'))
        try:
            approved('post', state, draft)
        except SystemExit:
            pass
        if stop == 'accepted':
            reviews[-1].update(state='COMMENTED', body='Other')
            assert go('accept', state)[1].endswith('> (accepted)\n> === description\n> Mine\n> === log\n> {"title": "a"}\n')
        text = go('gather', url, dest)[1]
        assert 'submit it as Comment' not in text and '<!-- round-seen:' not in text, stop  # only post, after its checks
        again = printed()
        assert ('=== reply' in again) == (stop in ('staged', 'lost reply')) and 'Mine' in again, stop
        write(again.partition('=== log')[0])
        if stop in ('submitted', 'described', 'accepted'):
            assert 'has no "=== log"' in go('check', state, draft)[1], stop
        write(again)
        assert go('check', state, draft)[0] == 0, stop
        approved('post', state, draft)
        pr['body'] = 'Mine'
        assert approved('post', state, draft)[0] == 0 and [json.loads(x)['title'] for x in open(log)] == ['a'], stop
        open(log, 'w').close()

    # What comes after staging belongs to the next round: a new thread, a status that changed, a comment, a merge. Only the
    # exact staged draft may go on, and post still hands out the body.
    for event, state_now in itertools.product(('person deleted', 'bot deleted', 'thread gone', 'description'), ('OPEN', 'MERGED')):
        world(one(), thread('T5', [{**say(9, 'gate', 'Rate limit reached, retry later'), 'author': {'login': 'gate', 'type': 'Bot'}}]))
        comments.extend({'id': i, 'user': {'login': who, 'type': kind}, 'body': 'hm', 'created_at': '2026-12-01T00:00:00Z'}
                        for i, who, kind in ((9, 'bo', 'User'), (10, 'gate', 'Bot')))
        go('gather', url, dest)
        write(plan + '=== description\nMine\n=== log\n{"thread_id":"T5","category":"status","decision":"skipped","reason":"quota"}')
        fail_on.append('pause')
        assert approved('post', state, draft)[0] == 6
        if event == 'description':
            pr['body'] = 'Edited by someone'
        elif event == 'thread gone':
            threads.pop()
        else:
            comments.pop(0 if event == 'person deleted' else 1)
        pr['state'] = state_now
        code, text = go('check', state, draft)
        assert code == 0 and ('description changed on GitHub' in text) == (event == 'description'), (event, text)
        fail_on.append('pause')
        assert approved('post', state, draft)[0] == 6, event
        pr.update(state='OPEN', body='Body')

    # An approval from before new feedback never survives gather, also not in a round that is already half way.
    for half, where in itertools.product(('described', 'lost id'), ('comment', 'thread')):
        world(one())
        go('gather', url, dest)
        write(plan + '=== description\nMine')
        if half == 'lost id':
            fail_on.append('lost id')
            exits(approved, 'post', state, draft)
            reviews.pop()
        else:
            assert approved('post', state, draft)[0] == 1
            threads[0]['comments']['nodes'].append(say(70, 'ann', 'not quite', 2))
            go('gather', url, dest)
            write('=== reply T1\nNow it is\n=== summary\nSecond')
        old = go('check', state, draft)[1].split('Approval token: ')[1].splitlines()[0]
        if where == 'comment':
            comments.append({'id': 9, 'user': {'login': 'bo', 'type': 'User'}, 'body': 'STOP', 'created_at': '2026-12-31T00:00:00Z'})
        else:
            threads[0]['comments']['nodes'].append(say(71, 'ann', 'STOP', 2))
        writes.clear()
        go('gather', url, dest)
        assert 'changed since approval' in exits(go, 'post', state, draft, old) and not writes, (half, where)

    for ids, where in (({}, 'stopped half way'), ({'T1': None}, 'stopped half way'), ({'T1': 'x'}, 'is staged, and not submitted yet')):
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            assert rnd.say_unfinished({'pending': 'p', 'text': {'replies': {'T1': 'Fixed'}, 'summary': 'Done', 'ids': ids}}, [])
        assert where in shown.getvalue(), (ids, shown.getvalue())

    for event in ('gather', 'no gather', 'MERGED', 'CLOSED'):
        world(one())
        go('gather', url, dest)
        write(plan)
        fail_on.append('pause')
        assert approved('post', state, draft)[0] == 6
        threads.append(two())
        comments.append({'id': 9, 'user': {'login': 'bo', 'type': 'User'}, 'body': 'what about four?', 'created_at': '2026-12-31T00:00:00Z'})
        if event in ('MERGED', 'CLOSED'):
            pr['state'] = event
        if event != 'no gather':
            text = go('gather', url, dest)[1]
            assert 'UNFINISHED' in text and 'is staged, and not submitted yet' in text and 'half way' not in text
            write(printed())
        code, text = go('check', state, draft)
        assert code == 0 and (event in ('MERGED', 'CLOSED')) == (event.lower() + ' now' in text), text
        assert event != 'gather' or 'T4 has no reply in the staged review' in text
        write(plan + 'more')
        assert go('check', state, draft)[0] == 1
        write(plan)
        fail_on.append('pause')
        code, text = approved('post', state, draft)
        assert code == 6 and 'submit as Comment' in text and '<!-- round-seen:' in text
        assert approved('post', state, draft)[0] == 0
        pr['state'] = 'OPEN'
        text = go('gather', url, dest)[1]
        assert 'Threads to answer (1)' in text and 'what about four?' in text

    # The answer to the creation is lost, then merged: post cannot finish that either.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('lost id')
    exits(approved, 'post', state, draft)
    pr['state'] = 'MERGED'
    code, text = go('gather', url, dest)
    assert code == 4 and 'cannot finish it; to start over' in text and 'run check and post' not in text
    reviews.pop()
    assert 'If the PR is still open, run gather' in go('discard', state)[1]

    # Partly staged, then merged: nothing more is written, and check names the way out.
    world(one(), two())
    go('gather', url, dest)
    write(both)
    fail_on.append('denied')
    exits(approved, 'post', state, draft)
    pr['state'] = 'MERGED'
    code, text = go('gather', url, dest)
    assert code == 4 and 'cannot finish it; to start over' in text and '> === reply T1' in text and 'run check and post' not in text
    code, text = go('check', state, draft)
    assert code == 1 and 'partly staged; to start over' in text and approved('post', state, draft)[0] == 1
    world(one())
    go('gather', url, dest)
    write(plan)
    fail_on.append('lost id')
    exits(approved, 'post', state, draft)
    pr['state'] = 'MERGED'
    assert 'may be partly staged; to start over' in go('check', state, draft)[1]

    # accept keeps knowing that the decisions of the same review are logged.
    world(one())
    go('gather', url, dest)
    write(full)
    assert approved('post', state, draft)[0] == 1
    threads[0]['comments']['nodes'][-1]['body'] = 'Reworded'
    go('accept', state)
    threads[0]['comments']['nodes'].append(say(70, 'ann', 'still broken', 2))
    go('gather', url, dest)
    write('=== reply T1\nNow it is\n=== summary\nSecond')
    assert go('check', state, draft)[0] == 0
    open(log, 'w').close()
    # And that those of another review are not.
    world(one())
    go('gather', url, dest)
    write(plan + '=== log\n{"title": "a"}')
    fail_on.append('pause')
    approved('post', state, draft)
    reviews[-1].update(state='COMMENTED', body='Other')
    go('accept', state)
    threads[0]['comments']['nodes'].append(say(70, 'ann', 'still broken', 2))
    go('gather', url, dest)
    write('=== reply T1\nNow it is\n=== summary\nSecond')
    assert 'not logged yet' in go('check', state, draft)[1]

    # The PR was merged before the round was finished: the draft and the JSON are still named, and they work.
    world(one())
    go('gather', url, dest)
    write(full)
    fail_on.append('interrupt')
    approved('post', state, draft)
    pr['state'] = 'MERGED'
    code, text = go('gather', url, os.path.join(tmp, 'elsewhere'))
    named = text.partition('Use this JSON: ')[2].strip()
    assert code == 4 and '> {"title": "a"}' in text and os.path.samefile(named, state)
    pr['body'] = 'Mine'
    assert approved('post', named, draft)[0] == 0 and len(open(log).readlines()) == 1
    assert 'UNFINISHED' not in go('gather', url, dest)[1]
    open(log, 'w').close()

    # A new reply waits until the decisions of the review that is out are logged.
    world(one())
    go('gather', url, dest)
    write(plan + '=== log\n{"title": "a"}')
    fail_on.append('interrupt')
    approved('post', state, draft)
    threads[0]['comments']['nodes'].append(say(70, 'ann', 'still broken', 2))
    go('gather', url, dest)
    second = '=== reply T1\nNow it is\n=== summary\nSecond\n=== log\n{"title": "b"}'
    write(second)
    code, text = go('check', state, draft)
    assert code == 1 and 'not logged yet' in text
    write(printed())
    assert approved('post', state, draft)[0] == 0
    go('gather', url, dest)
    write(second)
    assert approved('post', state, draft)[0] == 0 and [json.loads(x)['title'] for x in open(log)] == ['a', 'b']
    open(log, 'w').close()

    # Once they are logged, or when there are none, a description that still waits doesn't stop the new reply.
    for logged in (True, False):
        world(one())
        go('gather', url, dest)
        write(plan + ('=== description\nMine\n=== log\n{"title": "a"}' if logged else ''))
        fail_on += [] if logged else ['interrupt']
        approved('post', state, draft)
        threads[0]['comments']['nodes'].append(say(70, 'ann', 'still broken', 2))
        go('gather', url, dest)
        write(second)
        assert approved('post', state, draft)[0] == 0 and len(sent_reviews()) == 2
        open(log, 'w').close()
    with contextlib.redirect_stdout(io.StringIO()) as shown:  # of two submitted by hand, the last one is what accept keeps
        rnd.say_unfinished({'by_hand': {'a': {'replies': {}, 'summary': 'older'}, 'b': {'replies': {}, 'summary': 'newer'}}}, [])
    assert 'newer' in shown.getvalue() and 'older' not in shown.getvalue()

    # The same after a review submitted by hand: check names the decisions that the next draft leaves out.
    world(one())
    go('gather', url, dest)
    write(plan + '=== log\n{"title": "a"}')
    fail_on.append('pause')
    approved('post', state, draft)
    reviews[-1].update(state='COMMENTED', body='Other')
    assert '{"title": "a"}' in printed()
    write('=== summary\nMore')
    assert 'leaves out:\n  {"title": "a"}' in go('check', state, draft)[1]
    write('=== summary\nMore\n=== log\n{"title": "a"}')
    assert 'leaves out' not in go('check', state, draft)[1]

    # Line breaks that only Unicode knows survive the printed draft.
    for sep in (chr(0x2028), chr(12), chr(13), '\n\n'):
        world(one())
        go('gather', url, dest)
        write(f'=== reply T1\nFirst{sep}second\n=== summary\nDone')
        fail_on.append('pause')
        approved('post', state, draft)
        write(printed())
        assert go('check', state, draft)[0] == 0, repr(sep)

    # What the last draft changed counts for the next session, not what was staged.
    world(one())
    go('gather', url, dest)
    write(full)
    assert approved('post', state, draft)[0] == 1
    write(plan + '=== description\nYours\n=== log\n{"title": "a"}\n{"title": "b"}')
    assert approved('post', state, draft)[0] == 1
    assert 'Yours' in printed() and '"b"' in printed() and 'Mine' not in printed()
    before = rnd.load(state)
    text = go('accept', state)[1]
    assert 'Yours' in text and 'Mine' not in text
    rnd.save(state, before)
    pr['body'] = 'Settled by hand'
    write(plan + '=== log\n{"title": "a"}\n{"title": "b"}')
    assert approved('post', state, draft)[0] == 0 and 'description' not in rnd.load(state)['submitted']['text']
    open(log, 'w').close()

    # The saved checkpoint is gone, so the link to it dangles: gather starts over.
    os.unlink(os.path.realpath(state))
    assert os.path.islink(state) and go('gather', url, dest)[0] == 0 and rnd.load(state)['n'] == 7
    os.unlink(state)
    os.symlink(os.path.join(tmp, 'gone.json'), state)
    assert go('gather', url, dest)[0] == 0 and rnd.load(state)['n'] == 7

    # Submitted by hand with the checkpoint line but another reply: it doesn't count as seen, also not once a second review is
    # staged, or staged and discarded.
    world(one())
    comments.append({'id': 9, 'user': {'login': 'bo', 'type': 'User'}, 'body': 'what about four?', 'created_at': '2026-12-01T00:00:00Z'})
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('pause')
    assert approved('post', state, draft)[0] == 6
    reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
    threads[0]['comments']['nodes'][-1]['body'] = 'Reworded'

    def listed():
        return 'what about four?' in go('gather', url, dest)[1].partition('since your last round')[2].partition('## Waiting')[0]
    assert listed()
    write('=== summary\nFour is fine')
    fail_on.append('pause')
    assert approved('post', state, draft)[0] == 6 and listed()
    assert 'already out' not in go('check', state, draft)[1]  # said before the second one was staged
    reviews.pop()
    go('discard', state)
    assert listed()

    # check compares the summary and the head with the staged review too. Another account can't accept or discard it, and only
    # a clear answer about this very review counts as deleted.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('pause')
    assert approved('post', state, draft)[0] == 6
    assert 'other replies' not in go('check', state, draft)[1]
    fail_on.append('omit')
    assert 'missing from the review list' in exits(go, 'check', state, draft)
    fail_on.clear()
    write('=== reply T1\nFixed\n=== summary\nOther')
    assert 'other replies or another summary' in go('check', state, draft)[1]
    write('=== reply T1\nFixed\n=== summary\nDone')
    # Later commits belong to the next round, local or pushed. The one the review was staged on must stay on the PR.
    staged_on = rnd.load(state)['text']['head']
    later = commit('fix.txt', 'fix\n')
    assert go('check', state, draft)[0] == 0
    fail_on.append('pause')
    polls.clear()
    code, text = approved('post', state, draft)
    assert code == 6 and staged_on in text and 'push first' not in text and not polls  # no wait for a push
    # The staged draft is still linted where it can change, and needs the right worktree and account.
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nproven')
    assert 'description: - banned word' in go('check', state, draft)[1]
    write('=== reply T1\nFixed\n=== summary\nDone')
    g('switch', '-q', 'base-work')
    assert 'run this from its worktree' in go('check', state, draft)[1]
    g('switch', '-q', 'fix/a')
    account = 'other'
    assert 'account changed' in exits(go, 'check', state, draft)
    account = 'me'
    settled_one = thread('T8', [say(80, 'ann', 'old')], resolved=True)
    threads.append(settled_one)
    assert 'has no reply in the staged review' not in go('check', state, draft)[1]
    threads.remove(settled_one)
    pr['headRefOid'] = later
    with patch.object(rnd.snapshot, 'have', return_value=True):
        code, text = go('check', state, draft)
        assert code == 0 and 'newer commits than' in text and staged_on in text.split('Approval token: ')[1]
        pr['headRefOid'] = first
        code, text = go('check', state, draft)
        assert code == 1 and 'no longer on the PR; to start over' in text
    pr['headRefOid'] = staged_on
    g('reset', '-q', '--hard', fixed)
    account = 'other'
    for command in ('accept', 'discard'):
        assert 'account changed' in exits(go, command, state)
    account = 'me'
    # Someone pushes a commit that is not here yet. A fetch that fails says nothing about the staged review.
    def push_elsewhere():
        g('push', '-qf', 'origin', f'{fixed}:refs/heads/theirs')
        pr['headRefOid'] = g('-C', '../o/r', 'commit-tree', f'{fixed}^{{tree}}', '-p', fixed, '-m', os.urandom(4).hex())
        g('-C', '../o/r', 'update-ref', 'refs/heads/theirs', pr['headRefOid'])

    push_elsewhere()
    assert rnd.still_on_pr(rnd.load(state), staged_on, pr['headRefOid'])  # fetches it
    push_elsewhere()
    with patch.object(rnd.snapshot, 'have', return_value=False):
        code, text = go('check', state, draft)
        assert code == 1 and 'could not be fetched: run this again' in text and 'start over' not in text
    code, text = go('check', state, draft)
    assert code == 0 and 'newer commits than' in text and 'Commits to push:\nnone' in text, text
    pr['headRefOid'] = staged_on

    # What others say after staging is shown, but nothing of what gather already listed, my own words or an answered thread.
    comments.append({'id': 30, 'user': {'login': 'bo', 'type': 'User'}, 'body': 'Also the README', 'created_at': '2026-12-31T00:00:00Z'})
    reviews.insert(0, rev(31, 'ann', 'CHANGES_REQUESTED', body='Also size 0'))
    mine_last = thread('T9', [say(90, 'ann', 'hm'), say(91, 'me', 'My answer', 2)])
    threads.append(mine_last)
    text = go('check', state, draft)[1]
    assert 'new since gather, @bo: Also the README' in text and 'new since gather, @ann: Also size 0' in text
    assert 'new since gather, @ann in T9: hm' in text and 'My answer' not in text and 'T9 has feedback' not in text and 'in T1' not in text and 'T9 has no reply' not in text
    mine_last.update(thread('T9', [say(90, 'ann', 'hm')]))
    assert 'T9 has no reply in the staged review' in go('check', state, draft)[1]
    go('gather', url, dest)
    assert 'new since gather' not in go('check', state, draft)[1]
    # The final post still names the thread that gather listed in between.
    code, text = approved('post', state, draft)
    assert code == 0 and 'T9 has feedback that the review that is out does not answer' in text and 'T1 has feedback' not in text, text

    # Submitted, then someone pushes and merges: gather cannot move this branch any more, and the round can still be finished.
    for by_hand in (False, True):
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone\n=== log\n{"title": "a"}')
        fail_on.append('pause')
        assert approved('post', state, draft)[0] == 6
        reviews[-1].update(state='COMMENTED', body='Other' if by_hand else rnd.load(state)['text']['review_body'])
        push_elsewhere()
        assert go('check', state, draft)[0] == (1 if by_hand else 0)  # nothing is left to push, so where the head is does not matter
        pr['state'] = 'MERGED'
        code, text = go('gather', url, dest)
        assert code == 4 and ('run accept' if by_hand else 'the review is out') in text and 'half way' not in text and 'draft what' not in text and 'second review' not in text, text
        assert ('restores the exact text' in text) == by_hand
        assert not by_hand or 'before any other gather' in text
        if by_hand:
            assert go('accept', state)[0] == 0
            write('=== summary\n(accepted)\n=== log\n{"title": "a"}')
        code, text = go('check', state, draft)
        assert code == 0 and 'Commits to push:\nnone' in text, text
        polls.clear()
        code, text = go('post', state, draft, text.split('Approval token: ')[1].splitlines()[0])
        assert code == 0 and text.endswith('the PR is merged\n') and not polls, text

    # Merged with a mistyped summary: restoring it works just as well. Once gather counted it as another review, only accept is left.
    for regathered in (False, True):
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone')
        fail_on.append('pause')
        assert approved('post', state, draft)[0] == 6
        reviews[-1].update(state='COMMENTED', body='Dnoe')
        if regathered:
            assert 'restoring its text no longer finishes it' in go('gather', url, dest)[1]
        pr['state'] = 'MERGED'
        text = go('gather', url, dest)[1]
        assert ('the only way to finish the round is to keep what you published: run accept' in text) == regathered
        if not regathered:  # with the text to restore, for a session that has no draft
            assert '> === reply T1\n> Fixed\n' in text and '> Done\n> \n> <!-- round-seen:' in text, text
            assert '> <!-- round-seen:' in approved('post', state, draft)[1]
            reviews[-1]['body'] = rnd.load(state)['text']['review_body']
            assert 'the review is out' in go('gather', url, dest)[1] and approved('post', state, draft)[0] == 0

    # Merged, and the branch is gone: a submitted or fully staged review can be finished from any checkout. An open PR needs its branch.
    for submitted in (False, True):
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone')
        fail_on.append('pause')
        assert approved('post', state, draft)[0] == 6
        if submitted:
            reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
        g('switch', '-q', 'base-work')
        assert 'run this from its worktree' in go('check', state, draft)[1]
        if not submitted:
            write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nbadsha')
            assert 'description: - banned word' in go('check', state, draft)[1]
            pr['state'] = 'MERGED'
            assert go('check', state, draft)[0] == 0
            write('=== reply T1\nFixed\n=== summary\nDone')
        pr['state'] = 'MERGED'
        code, text = go('check', state, draft)
        assert code == 0 and 'Commits to push:\nnone' in text, text
        assert approved('post', state, draft)[0] == 0
        # The checkout may lack the commits that the description names. The author applies the edit, or drops it.
        write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nbadsha')
        rnd.save(state, {**rnd.load(state), 'done': False})
        assert go('check', state, draft)[0] == 0
        code, text = approved('post', state, draft)
        assert code == 1 and 'They apply it on GitHub, or take' in text and 'worktree' not in text
        pr['body'] = 'badsha'
        assert approved('post', state, draft)[0] == 0

    # The review is out, commits are held back and a bot pushes: check still gives the token that finishes the round.
    world(one())
    go('gather', url, dest)
    commit('fix.txt', 'fix\n')
    go('hold', state)
    write('=== reply T1\nLater\n=== summary\nDone\n=== description\nMine')
    assert approved('post', state, draft)[0] == 1
    push_elsewhere()
    write('=== summary\nDone')
    code, text = go('check', state, draft)
    assert code == 0 and 'Commits to push:\nnone' in text, text
    assert go('post', state, draft, text.split('Approval token: ')[1].splitlines()[0])[0] == 0

    # Fully staged, then merged: post can still finish it, and local commits have nowhere to go.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nLater\n=== summary\nDone')
    fail_on.append('pause')
    assert approved('post', state, draft)[0] == 6
    pr['state'] = 'MERGED'
    commit('fix.txt', 'fix\n')
    code, text = go('gather', url, dest)
    assert code == 4 and 'run check and post again' in text and 'start over' not in text
    code, text = go('check', state, draft)
    assert code == 0 and 'Commits to push:\nnone' in text

    # A no to the push, and a yes in a later round: that push goes first, then the replies can name it.
    world(one())
    go('gather', url, dest)
    sha = commit('fix.txt', 'fix\n')
    go('hold', state)
    go('gather', url, dest)
    write('=== reply T1\nLater\n=== summary\nDone')
    assert f'Checked SHA: {sha}' in go('check', state, draft)[1]
    pr['headRefOid'] = sha
    go('gather', url, dest)
    write(f'=== reply T1\nFixed in {sha}\n=== summary\nDone')
    code, text = go('check', state, draft)
    assert code == 0 and go('post', state, draft, text.split('Approval token: ')[1].splitlines()[0])[0] == 6

    # A closed PR gets nothing new, also when its head is elsewhere. An open one needs that head first.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nLater\n=== summary\nDone')
    push_elsewhere()
    assert 'is not in this branch' in go('check', state, draft)[1]
    pr['state'] = 'CLOSED'
    code, text = go('check', state, draft)
    assert code == 1 and 'the PR is closed now' in text and 'is not in this branch' not in text

    # A round without threads is resumed like any other, and an approved commit that is not on the PR yet has to be pushed.
    world(revs=[rev(1, 'ann', 'COMMENTED', body='Size 0?')])
    go('gather', url, dest)
    write('=== summary\nDone')
    fail_on.append('interrupt')
    assert approved('post', state, draft)[0] == 6
    round_id = rnd.load(state)['round_id']
    go('gather', url, dest)
    assert rnd.load(state)['round_id'] == round_id and approved('post', state, draft)[0] == 0
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    new_head = commit('fix.txt', 'fix\n')
    token = go('check', state, draft)[1].split('Approval token: ')[1].splitlines()[0]
    code, text = go('post', state, draft, token)
    assert code == 1 and f'{new_head} is not on the PR yet: push it first' in text and not writes
    g('reset', '-q', '--hard', fixed)
    assert 'write the draft first' in exits(go, 'check', state, os.path.join(tmp, 'no-draft.md'))

    for answer in ('{"data":{"node":null},"errors":[{"type":"FORBIDDEN"}]}',
                   '{"data":{"node":{"id":"R20","fullDatabaseId":"20","state":"COMMENTED","author":{"login":"ann"}}}}',
                   '{"data":{"node":{"id":"R99","fullDatabaseId":"20","state":"COMMENTED","author":{"login":"me"}}}}'):
        with patch.object(rnd.snapshot, 'run', return_value=subprocess.CompletedProcess(['gh'], 0, answer, '')):
            assert 'Cannot reconcile' in exits(rnd.review_node, 'R20', 'me')
    with patch.object(rnd.snapshot, 'run', return_value=subprocess.CompletedProcess(['gh'], 1, answer.replace('R99', 'R20'), '')):
        assert 'Cannot reconcile' in exits(rnd.review_node, 'R20', 'me')
    assert 'run gather first' in exits(rnd.load, 'no-such.json')
    for good in ('https://github.com/me/r', 'https://user@github.com/me/r.git', 'git@github.com:me/r.git', 'ssh://git@github.com/me/r.git', 'ssh://git@ssh.github.com:443/me/r.git'):
        assert rnd.github_url(good, 'me/r'), good
    for wrong in ('https://github.com@evil.com/me/r', 'https://evil.com/@github.com/me/r', 'https://github.com.evil.com/me/r', 'git@work:me/r.git', 'https://user@github.com/you/r'):
        assert not rnd.github_url(wrong, 'me/r'), wrong
    assert rnd.fork_repo({'headRepository': None, 'headRepositoryOwner': None}) is None  # a deleted fork

    # A bot that replaces its comment after the push is only a note. A person who withdraws one stops the post.
    for who, kind, expected in (('gate[bot]', 'Bot', 0), ('bo', 'User', 1)):
        world(one())
        comments.append({'id': 9, 'user': {'login': who, 'type': kind}, 'body': 'v1', 'created_at': '2026-12-01T00:00:00Z'})
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone')
        comments.clear()
        assert go('check', state, draft)[0] == 1
        code, text = approved('post', state, draft)
        assert code == expected and 'comment-9' in text and 'was deleted' in text

    # Starting a second review clears stale submitted state so a mid-round failure never prints contradictory UNFINISHED text.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed 1\n=== summary\nRound 1\n=== description\nDesc 1')
    assert approved('post', state, draft)[0] == 1
    threads.append(two())
    go('gather', url, dest)
    write('=== reply T4\nFixed 2\n=== summary\nRound 2\n=== description\nDesc 2')
    fail_on += ['pause']
    assert approved('post', state, draft)[0] == 6
    assert rnd.load(state)['submitted'] is None and 'word for word' not in go('gather', url, dest)[1]

    # Retried post checks PR state, branch and head fetchability before manual handoff, and handles statusCheckRollup: None.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nPlain new body')
    assert approved('post', state, draft)[0] == 1
    pr['state'] = 'MERGED'
    assert 'merged now' in approved('post', state, draft)[1] and pr['body'] == 'Body'
    pr['state'] = 'OPEN'
    g('switch', '-q', 'base-work')
    assert 'run this from its worktree' in approved('post', state, draft)[1] and pr['body'] == 'Body'
    g('switch', '-q', 'fix/a')
    pr['headRefOid'] = 'f' * 40
    plain = open(draft).read()
    for named in (first[:9], 'abcdef012345'):  # known here or not: without the head, nobody can say if it is on the PR
        write(plain.replace('Plain new body', f'See {named}'))
        assert 'could not be fetched' in approved('post', state, draft)[1]
    write(plain)
    pr['statusCheckRollup'] = None
    assert 'manually' in approved('post', state, draft)[1]
    pr['body'] = 'Plain new body'
    code, text = approved('post', state, draft)
    assert code == 0 and 'checks: 0' in text
    pr['statusCheckRollup'] = [{'context': 'ci', 'state': 'EXPECTED'}]
    polls.clear()
    assert '0 started, 1 not started' in approved('post', state, draft)[1]
    assert polls == ['mergeable,statusCheckRollup'] * 10
    pr.update(statusCheckRollup=[{'name': 'ci', 'status': 'COMPLETED', 'conclusion': 'SUCCESS'}], mergeable='UNKNOWN')
    polls.clear()
    assert 'mergeable: UNKNOWN' in approved('post', state, draft)[1] and len(polls) == 10
    pr['mergeable'] = 'MERGEABLE'
    pr['statusCheckRollup'] = []
    before = rnd.load(state)
    for had, count in ([], 3), ([{'name': 'ci'}], 10):  # no CI, or checks that did not start yet
        rnd.save(state, {**before, 'pr': {**before['pr'], 'statusCheckRollup': had}})
        polls.clear()
        assert approved('post', state, draft)[0] == 0 and len(polls) == count
    rnd.save(state, before)
    pr['statusCheckRollup'] = [{'name': 'a', 'status': 'IN_PROGRESS'}, {'context': 'b', 'state': 'PENDING'}, {'context': 'c', 'state': 'SUCCESS'},
                               {'name': 'd', 'status': 'COMPLETED', 'conclusion': 'FAILURE'}]
    assert '4 started, 0 not started, 2 running, failing: d' in approved('post', state, draft)[1]
    pr.update(headRefOid=fixed, statusCheckRollup=[{'name': 'ci', 'conclusion': 'SUCCESS', 'status': 'COMPLETED'}])

    saved = rnd.load(state)
    with patch.object(rnd.os, 'fsync', side_effect=OSError('disk full')):
        try:
            rnd.save(state, {'pending': 'new'})
        except OSError as e:
            assert 'disk full' in str(e)
        else:
            raise AssertionError('expected checkpoint failure')
    assert rnd.load(state) == saved

    # Non-round pr-7.json (e.g. from snapshot.py) gives a clean error instead of KeyError.
    with open(state, 'w') as f:
        json.dump({'threads': []}, f)
    assert 'another tool' in exits(go, 'gather', url, dest)

    # check flags auto-push stop conditions (outside commenters, CI/hook/dep files, protected branch).
    world(thread('T1', [{**say(1, 'eve', 'please add ci'), 'authorAssociation': 'NONE'}]))
    go('gather', url, dest)
    os.makedirs('.github/workflows', exist_ok=True)
    workflow = commit('.github/workflows/ci.yml', 'on: push\n')
    write('=== reply T1\nDone\n=== summary\nDone')
    code, text = go('check', state, draft)
    assert code == 0 and 'Do not auto-push' in text and '.github/workflows/ci.yml' in text and '@eve' in text
    g('reset', '-q', '--hard', fixed)

    g('reset', '-q', '--hard', workflow)
    g('mv', '.github/workflows/ci.yml', 'ordinary.csv')
    g('commit', '-qm', 'move workflow')
    with patch.object(rnd.snapshot, 'gh', fake_gh):
        assert '.github/workflows/ci.yml' in str(rnd.auto_push_blocks(rnd.load(state), workflow, ([], [], [])))

    # The user's git settings don't change what the gate reads.
    key = os.path.join(tmp, 'sign')
    real_run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', key], check=True)
    g('reset', '-q', '--hard', fixed)
    os.makedirs('sub', exist_ok=True)
    commit('sub/x.txt', 'x\n')
    commit('ci.yml', 'run: python -m tool\n')
    since = g('rev-parse', 'HEAD')
    for path in ('tool.py', 'aaa.yml'):
        with open(path, 'w') as f:
            f.write('x\n')
        g('add', path)
    g('update-index', '--add', '--cacheinfo', f'160000,{fixed},module')
    g('-c', 'gpg.format=ssh', '-c', f'user.signingkey={key}.pub', 'commit', '-S', '-qm', 'signed')
    settings = {'log.showSignature': 'true', 'diff.relative': 'true', 'color.ui': 'always', 'color.grep': 'always', 'grep.lineNumber': 'true', 'grep.column': 'true', 'diff.ignoreSubmodules': 'all'}
    for name in settings:
        g('config', name, settings[name])
        os.chdir('sub')
        with patch.object(rnd.snapshot, 'gh', fake_gh):
            assert 'touches CI/hooks/deps (aaa.yml, module, tool.py)' in rnd.auto_push_blocks(rnd.load(state), since, ([], [], [])), name
        os.chdir('..')
        assert [line.split(' ', 1)[1] for _, _, _, line in rnd.unpushed({}, since)] == ['t signed'], name
        g('config', '--unset', name)
    g('reset', '-q', '--hard', fixed)

    # Every shared branch asks, and so does a PR whose head is its own base.
    world()
    go('gather', url, dest)
    commit('ordinary.csv', 'change')

    def blocks(since=fixed, **changed):
        saved = rnd.load(state)
        with patch.object(rnd.snapshot, 'gh', fake_gh), contextlib.redirect_stdout(io.StringIO()):
            return '; '.join(rnd.auto_push_blocks({**saved, 'pr': {**saved['pr'], **changed}}, since, ([], [], [])))
    assert not blocks()
    assert not blocks(headRefName='release-notes')
    for name in ('release/1', 'release-2.0', 'release_v2', 'prod/eu', 'hotfix/x', 'develop'):
        assert f'protected or shared branch ({name})' in blocks(headRefName=name)
    assert 'protected or shared branch (fix/a)' in blocks(baseRefName='fix/a')

    # What only the base changed is not this round's: a clean base merge doesn't ask, a resolution in a risky file does.
    # A script that only a workflow on the base runs asks too.
    world()
    go('gather', url, dest)
    base_was = g('rev-parse', 'refs/remotes/origin/main')
    g('switch', '-q', '--detach', base_was)
    os.makedirs('.github/workflows', exist_ok=True)
    commit('.github/workflows/base.yml', 'on: pull_request\njobs:\n  x:\n    steps:\n      - run: python run_all.py\n')
    g('update-ref', 'refs/remotes/origin/main', commit('uv.lock', 'base\n'))
    g('switch', '-q', 'fix/a')
    g('merge', '-q', '--no-ff', '-m', 'merge base', 'refs/remotes/origin/main')
    commit('ordinary.csv', 'change')
    assert not blocks()
    g('reset', '-q', '--hard', fixed)
    commit('run_all.py', 'changed\n')
    assert '(run_all.py)' in blocks()
    g('reset', '-q', '--hard', fixed)
    ours = commit('uv.lock', 'ours\n')
    real_run(['git', 'merge', '-q', 'refs/remotes/origin/main'], capture_output=True, check=False)
    commit('uv.lock', 'resolved\n')
    assert '(uv.lock)' in blocks(ours)
    g('reset', '-q', '--hard', fixed)
    g('update-ref', 'refs/remotes/origin/main', base_was)

    # A workflow can run changed code directly, or through a shell wrapper. Tests are exempt.
    world()
    go('gather', url, dest)
    os.makedirs('.github/workflows', exist_ok=True)
    commit('.github/workflows/build.yml', 'on: push\njobs:\n  build:\n    steps:\n      - run: python build.py && bash wrap.sh && python test_build.py\n')
    commit('specs.yml', 'run: python scripts/gen_spec.py && bash build.spec.sh && python app_spec.py && python test_x.py && go run a_test.go && npx b.spec.ts && ruby c_spec.rb && python tests/d.py && python e_test.py && sh test_data.sh\n')
    assert rnd.ci_scripts(['scripts/gen_spec.py', 'build.spec.sh', 'app_spec.py', 'test_x.py', 'a_test.go', 'b.spec.ts', 'c_spec.rb', 'tests/d.py', 'e_test.py', 'test_data.sh']) == {
        'scripts/gen_spec.py', 'build.spec.sh', 'app_spec.py', 'test_data.sh'}
    commit('wrap.sh', 'python helper.py\npython -m tools.gen && python -m top && python -m pack\n')
    run_as_module = {'src/tools/gen.py', 'top.py', 'src/top.py', 'pack/__main__.py', 'pack/__init__.py', 'src/pack/__main__.py', 'src/pack/__init__.py'}
    assert rnd.ci_scripts([*run_as_module, 'tools/other.py', 'hel.py', 'src/hel.py']) == run_as_module
    for name, line in (('Dockerfile', 'CMD ["python", "-m", "tool"]'), ('compose.yml', 'command: ["python3","-m","tool"]'), ('ci.yml', 'run: python -Im tool'),
                       ('ci.yml', 'run: python -mtool'), ('ci.yml', 'args:\n  - -m\n  - tool'), ('ci.yml', "run: python -m 'tool.sub'")):
        commit(name, line + '\n')
        assert rnd.ci_scripts(['src/tool.py', 'src/too.py', 'src/other.py']) == {'src/tool.py'}, line
        commit(name, 'run: pip install toolbox && python my_tool.py\n')
        assert not rnd.ci_scripts(['src/tool.py']), line
    commit('node.yml', 'run: tsx "./job" && node lib && node dist/compiled.js && node \\\n  tools/split\n')
    commit('pyproject.toml', '[project.scripts]\nmytool = "entry:start"\n')
    called = {'job.ts', 'src/compiled.ts', 'tools/split.js', 'entry.py', 'mytool.py'}
    assert rnd.ci_scripts([*called, 'gen.test.js', 'splitter.js']) == called
    unnamed = {'main.py', 'src/main.go', 'index.js', 'web/index.ts', 'pkg/__init__.py', '__main__.py', 'scripts/zz1.py', 'script/zz2.py', 'ci/zz3.py', 'x/bin/zz4.py', 'zz5.sh', 'zz6.bash', 'zz7.ps1', 'zz8.cmd', 'zz9.bat'}
    assert rnd.ci_scripts([*unnamed, 'lib/zz.py', 'domain.go', 'src/main_loop.py']) == unnamed
    assert rnd.ci_scripts(['build.py', 'helper.py', 'scripts/build.sh', 'test_build.py', 'app.py']) == {'build.py', 'helper.py', 'scripts/build.sh'}
    built = g('rev-parse', 'HEAD')
    commit('build.py', 'changed\n')
    assert '(build.py)' in blocks(built)
    built = g('rev-parse', 'HEAD')
    commit('makefile', 'test:\n')
    commit('sub.justfile', 'test:\n')
    assert '(makefile, sub.justfile)' in blocks(built)
    for path in ('docs/prod.rst', 'src/config.ts', 'src/app.js', 'data/global.jsonl', 'src/build.py', 'src/a.tsx', 'README', 'x/LICENSE', 'src/profile.py', 'src/upload_file.py', 'logo.PNG', '.gitignore', 'a/.editorconfig', '.github/ISSUE_TEMPLATE/bug.md',
                 'src/makefiles.py', 'src/environment.py', 'src/lockfile.py', 'cmd/domain.go'):
        assert not rnd.sensitive(path), path
    for path in '''
        .appveyor.yml .babelrc.js .cargo/config .claude/skills/a.md .devcontainer/devcontainer.json .drone.yml .envrc .eslintrc
        .eslintrc.json .gitattributes .github/actions/x/run.js .github/workflows/ci.yml .gitlab-ci.yml .gitmodules .justfile
        .lefthook-local.yaml .mise.toml .npmrc .semaphore/semaphore.yml .teamcity/settings.kts .tool-versions .woodpecker.yml
        .woodpecker/test.yaml .yarnrc .yarnrc.yml BUILD BUILD.bazel Brewfile CMakeLists.txt Directory.Packages.props Dockerfile.dev
        Gemfile Gruntfile.js Justfile MODULE.bazel Makefile NuGet.Config Package.resolved Package.swift Pipfile Podfile Procfile Rakefile
        Taskfile.ci.yml Taskfile.dist.yaml Vagrantfile.local WORKSPACE a.csproj a.fsproj a.gemspec a.gradle a.kts a.podspec a.props
        a.targets a.vbproj action.yml actions/setup/action.yaml amplify.yml angular.json any.lock app/app.csproj appveyor.yml
        azure-pipelines.yml bitbucket-pipelines.yml build.gradle build.rs build.sbt build.xml build.zig buildspec.yml bun.lockb
        ci.makefile cloudbuild.json cloudbuild.yaml compose.prod.yaml composer.json composer.lock conda-lock.yml deno.json deno.lock
        docker-compose.yml environment.yml eslint.config.js flake.lock flake.nix fly.toml global.json go.mod go.sum go.work
        gradle.properties gradle/libs.versions.toml gradle/wrapper/gradle-wrapper.properties gulpfile.js justfile lefthook.ci.yml
        lefthook.yml lerna.json meson.build mix.exs my.dockerfile netlify.toml new/any.toml noxfile.py npm-shrinkwrap.json nx.json
        package-lock.json package.json packages.config packages.lock.json pdm.lock pnpm-lock.yaml pnpm-workspace.yaml pom.xml pubspec.yaml
        pytest.ini render.yaml requirements-dev.txt requirements/dev.in requirements/prod.txt scripts/check.sh settings.gradle.kts
        setup.cfg setup.py taskfile.yml tox.ini turbo.json vercel.json vite.config.ts web/vitest.config.mts wrangler.jsonc x.cmake
        x.config.cjs x.config.js x.config.mts x.config.tsx x.jenkinsfile x/GNUmakefile
        Dockerfile-gpu Dockerfile_gpu Dockerfile.go cloudbuild-prod.yaml cloudbuild.prod.yaml buildspec-test.yml lefthook-local.yml Taskfile-ci.yml
        fastlane/Fastfile Earthfile SConstruct SConscript magefile.go Makefile.am karma.conf.js hatch_build.py tasks.py docs/conf.py fabfile.py
        dev-requirements.txt constraints.txt config/config.exs vitest.workspace.ts jest.setup.js
        dangerfile.ts Jakefile.js rakefile.rb makefile.py unknown.tool NEWTOOL data/values.json x.tf vendor/lib.so
    '''.split():
        assert rnd.sensitive(path), path
    for i, runner in enumerate(('taskfile.yml', '.lefthook.yml', 'tox.ini', 'sub/noxfile.py', '.pre-commit-config.yaml', 'actions/setup/action.yml',
                                'composer.json', 'sub/build.gradle', 'pom.xml', 'setup.py', 'sub/package.json', 'sub/run.sh', 'Taskfile.ci.yml', 'build/common.makefile',
                                'lefthook.ci.yml', '.github/workflows/auto-lock.yml', '.github/workflows/dependency-lock.yaml', 'deploy/unknown-runner.toml', 'bin2/run')):
        os.makedirs(os.path.dirname(runner) or '.', exist_ok=True)
        commit(runner, f'run_{i}\n')
        assert rnd.ci_scripts([f'run_{i}', 'other']) == {f'run_{i}'}, runner
    commit('names.sh', 'test -f SKILL.md && test -f logo.PNG\n')
    assert not rnd.ci_scripts(['x/SKILL.md', 'logo.PNG'])
    for i, other in enumerate(('.github/CODEOWNERS', 'LICENSE', 'notes.csv', '.claude/notes.md', 'package-lock.json')):  # these run nothing
        os.makedirs(os.path.dirname(other) or '.', exist_ok=True)
        commit(other, f'idle_{i}\n')
        assert not rnd.ci_scripts([f'idle_{i}']), other
    os.chdir('actions')  # the whole repository counts, wherever this runs
    assert rnd.ci_scripts(['run_0']) == {'run_0'}
    os.chdir('..')
    assert rnd.ci_scripts(['app.py'], 'no-such-ref') == {'app.py'}  # a failed search rules nothing out
    g('reset', '-q', '--hard', fixed)

    world(thread('T1', [{**say(1, 'ann', 'fix it'), 'authorAssociation': 'MEMBER'}]))
    # The remote advertises fix/a even when origin/HEAD is absent or points at main.
    g('-C', '../o/r', 'symbolic-ref', 'HEAD', 'refs/heads/fix/a')
    go('gather', url, dest)
    commit('ordinary.csv', 'change')
    write('=== reply T1\nFixed\n=== summary\nDone')
    for cached in ('--delete', 'main'):
        g('remote', 'set-head', 'origin', cached)
        assert 'protected or shared branch (fix/a)' in go('check', state, draft)[1]
    g('-C', '../o/r', 'symbolic-ref', 'HEAD', 'refs/heads/main')
    assert 'Do not auto-push' not in go('check', state, draft)[1]
    g('remote', 'set-url', '--push', 'origin', '/missing/destination')
    assert 'cannot verify the push destination' in go('check', state, draft)[1]
    g('clone', '-q', '--bare', '../o/r', '../elsewhere/fork.git')  # reachable, but another repository
    g('remote', 'set-url', '--push', 'origin', os.path.realpath('../elsewhere/fork.git'))
    assert 'cannot verify the push destination' in go('check', state, draft)[1]
    g('clone', '-q', '--bare', '../o/r', '../elsewhere/o/r.git')  # a local mirror: a push there never reaches the PR
    g('remote', 'set-url', '--push', 'origin', os.path.realpath('../elsewhere/o/r.git'))
    assert 'cannot verify the push destination' in go('check', state, draft)[1]
    g('config', '--unset', 'remote.origin.pushurl')
    g('switch', '-qc', 'staging')
    pr['headRefName'] = 'staging'
    go('gather', url, dest)
    commit('f.txt', 'fixed\n')
    write('=== reply T1\nFixed\n=== summary\nDone')
    code, text = go('check', state, draft)
    assert code == 0 and 'Do not auto-push' in text and 'protected or shared branch (staging)' in text
    pr['headRefName'] = 'fix/a'

    # The pasted summary was changed, but its hidden line is intact: still another review than the approved one.
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone')
    fail_on.append('pause')
    assert approved('post', state, draft)[0] == 6
    assert 'PENDING REVIEW' not in go('gather', url, dest)[1]  # it knows its own
    body = rnd.load(state)['text']['review_body']
    reviews[-1].update(state='COMMENTED', body=body.replace('Done', 'Not done'))
    assert 'submitted by hand' in approved('post', state, draft)[1]

    # check reads the staged review: a reply edited, removed, replaced or added on GitHub stops it before anyone approves.
    for change in ('edited', 'removed', 'replaced', 'added', 'body'):
        world(one(), two())
        go('gather', url, dest)
        write(both)
        fail_on.append('pause')
        assert approved('post', state, draft)[0] == 6 and go('check', state, draft)[0] == 0
        nodes = threads[0]['comments']['nodes']
        if change == 'edited':
            nodes[-1]['body'] = 'Different'
        elif change == 'removed':
            nodes.pop()
        elif change == 'replaced':
            nodes[-1]['id'] = 'other'
        elif change == 'added':
            nodes.append({**nodes[-1], 'id': 'extra', 'body': 'More'})
        else:
            reviews[-1]['body'] = 'Typed on GitHub'
        code, text = go('check', state, draft)
        assert code == 1 and 'pending re' in text, change

    # Only a round in flight keeps its approval through a gather. A new work list needs a new one.
    def token():
        return go('check', state, draft)[1].split('Approval token: ')[1].splitlines()[0]
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nMine')
    old = token()
    go('gather', url, dest)
    assert token() != old and 'changed since approval' in exits(go, 'post', state, draft, old)
    assert approved('post', state, draft)[0] == 1
    old = token()
    go('gather', url, dest)
    pr['body'] = 'Mine'
    assert go('post', state, draft, old)[0] == 0

    # Commits from before the round are not declined ones, however often gather runs. A held one that was published is settled.
    world(one())
    before_round = commit('early.txt', 'x\n')
    for _ in range(2):
        go('gather', url, dest)
        assert rnd.load(state)['held'] == [before_round] and not rnd.load(state)['declined']
    after = commit('late.txt', 'x\n')
    assert rnd.unpushed({**rnd.load(state), 'held': [before_round]}, before_round) == [(False, False, after, rnd.out('log', '-1', '--format=%h %an %s'))]
    # Only commits count as cited: a file's ID in quoted output is no commit.
    assert rnd.cited_commits([g('rev-parse', 'HEAD:late.txt'), after[:8]]) == {after}

    # A resolved thread that appeared after a round without any thread is shown.
    empty = rev(2, 'me', 'COMMENTED', 'Round\n\n<!-- round-seen:  keys: |  keys: |  keys: -->')
    world(thread('T3', [say(4, 'ann', 'settled elsewhere')], resolved=True), revs=[empty])
    assert 'Read again (1)' in go('gather', url, dest)[1]

    # State that belongs to another account, or two unfinished copies of a round, are never mixed.
    world(one())
    go('gather', url, dest)
    copy = os.path.join(tmp, 'copy')
    os.makedirs(copy)
    for change, message in (({'me': 'other'}, 'that @other started: switch back to that account'), ({'n': 8}, 'an unfinished round of o/r#8'), ({}, 'Two round checkpoints')):
        with open(os.path.join(copy, 'pr-7.json'), 'w') as f:
            json.dump({**rnd.load(state), **change}, f)
        assert message in exits(go, 'gather', url, copy)
    good_state = rnd.load(state)
    rnd.save(state, {**good_state, 'me': 'other'})
    assert 'Unexpected repository, PR or account' in exits(go, 'gather', url, os.path.join(tmp, 'third'))
    rnd.save(state, good_state)
    stray = os.path.join(tmp, 'stray.json')
    os.symlink(os.path.join(copy, 'pr-7.json'), stray)
    assert 'outside the private state directory' in exits(rnd.save, stray, {})
    with patch.object(rnd, 'out', return_value='git version 2.37.1'):
        assert 'requires Git 2.38' in exits(rnd.gather, '7', copy)

    # The branch is checked out elsewhere: name that worktree.
    g('switch', '-q', 'base-work')
    g('worktree', 'add', '-q', '../elsewhere/wt', 'fix/a')
    assert f"It is checked out in {os.path.realpath('../elsewhere/wt')}:" in go('gather', url, dest)[1]
    g('worktree', 'remove', '../elsewhere/wt')
    assert 'No worktree has it' in go('gather', url, dest)[1]
    g('switch', '-q', 'fix/a')

    # A fork's branch with the name of our own base never moves it. A shallow clone is named as the cause.
    world(one())
    g('reset', '-q', '--hard', first)
    pr.update(isCrossRepository=True, headRepository={'id': 'R', 'name': 'fork'}, headRepositoryOwner={'login': 'me'}, headRefOid=head)  # as gh 2.46
    assert go('gather', url, dest)[0] == 5 and g('rev-parse', 'HEAD') == first  # tracks origin/fix/a
    g('remote', 'add', 'fork', 'https://github.com/me/fork.git')
    for branch in ('other', 'fix/a'):
        g('update-ref', f'refs/remotes/fork/{branch}', head)
        g('branch', '--set-upstream-to', f'fork/{branch}')
        code, text = go('gather', url, dest)
        if branch == 'other':
            assert code == 5 and 'upstream' in text and g('rev-parse', 'HEAD') == first
        else:
            assert code == 0 and g('rev-parse', 'HEAD') == head, text
    g('config', 'branch.fix/a.remote', 'https://github.com/me/fork.git')  # a URL instead of a remote's name
    assert go('gather', url, dest)[0] == 0
    with patch.object(rnd, 'default_branch', return_value='main') as lookup:
        assert not rnd.auto_push_blocks(rnd.load(state), head, ([], [], []))
        lookup.assert_called_once_with('https://github.com/me/fork.git')
    g('config', 'branch.fix/a.remote', 'https://me:s3cret@github.com/me/fork.git')
    with patch.object(rnd, 'default_branch', return_value='main'):
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            assert not rnd.auto_push_blocks(rnd.load(state), head, ([], [], []))
    assert 'https://github.com/me/fork.git' in printed.getvalue() and 's3cret' not in printed.getvalue()
    g('config', 'branch.fix/a.remote', 'https://github.com/other/fork.git')
    assert go('gather', url, dest)[0] == 5
    g('config', 'branch.fix/a.remote', 'fork')
    with patch.object(rnd, 'default_branch', return_value=None):
        code, text = go('gather', url, dest)
        assert code == 5 and 'cannot verify the default branch' in text
    # A fork's push URL, not the base remote, determines the protected branch.
    with patch.object(rnd, 'default_branch', return_value='fix/a') as lookup:
        assert 'protected or shared branch (fix/a)' in rnd.auto_push_blocks(rnd.load(state), head, ([], [], []))
        lookup.assert_called_once_with('https://github.com/me/fork.git')
    g('remote', 'set-url', '--add', '--push', 'fork', 'https://github.com/me/fork.git')
    g('remote', 'set-url', '--add', '--push', 'fork', 'https://github.com/me/second.git')
    with patch.object(rnd, 'default_branch') as lookup:
        assert 'cannot verify the push destination' in str(rnd.auto_push_blocks(rnd.load(state), head, ([], [], [])))
        lookup.assert_not_called()
    g('switch', '-qc', 'main', first)
    pr.update(headRefName='main', isCrossRepository=True)
    code, text = go('gather', url, dest)
    assert code == 5 and "this repository's own" in text and g('rev-parse', 'main') == first
    pr['baseRefName'] = 'fix/a'  # nor the default branch, whatever the PR targets
    g('remote', 'set-head', 'origin', '--delete')
    code, text = go('gather', url, dest)
    assert code == 5 and "this repository's own" in text and g('rev-parse', 'main') == first
    g('remote', 'set-head', 'origin', 'main')
    code, text = go('gather', url, dest)
    assert code == 5 and "this repository's own" in text and g('rev-parse', 'main') == first
    pr.update(headRefName='fix/a', baseRefName='main', isCrossRepository=False)
    g('clone', '-q', '--depth', '1', '-b', 'fix/a', f'file://{tmp}/o/r', '../shallow')
    os.chdir('../shallow')
    assert 'shallow' in exits(go, 'gather', url, dest)
    os.chdir('../clone')

    def submit_post(path=state, draft_file=draft, after=False):
        saved = rnd.load(path)
        target = saved['text']['head'] if saved.get('pending') else (late[0] if late else pr['headRefOid'])
        with open(draft_file, 'rb') as f:
            digest = rnd.approval_token(saved, target, hashlib.sha256(f.read()).hexdigest())
        return go(*(('post', path, draft_file, digest, '--submit') if after else ('post', '--submit', path, draft_file, digest)))

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nUpdated body\n=== log\n{"title": "t1", "decision": "applied"}\n')
    tok = token()
    polls.clear()
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 0 and reviews[-1]['html_url'] in text and 'MERGEABLE' in text, text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest'], writes
    assert reviews[-1]['state'] == 'COMMENTED' and reviews[-1]['body'] == f"Done\n\n<!-- round-seen: {rnd.load(state)['marker']} -->"
    assert pr['body'] == 'Updated body' and 'mergeable,statusCheckRollup' in polls
    saved = rnd.load(state)
    assert saved['done'] and saved['pending'] is None and saved['submitted']['url'] == reviews[-1]['html_url'] and saved['submitted']['logged']
    assert [json.loads(x)['title'] for x in open(log)] == ['t1']
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 0 and writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']
    assert len(open(log).readlines()) == 1

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nAfter body\n')
    tok = token()
    code, text = go('post', state, draft, tok, '--submit')
    assert code == 0 and writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']
    assert reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'After body' and rnd.load(state)['done']

    writes.clear()
    assert exits(go, 'post', '--bogus', state, draft, tok)
    assert exits(go, 'post', state, draft, tok, '--bogus')
    assert exits(go, 'post', '--submit', state, draft)
    for bad_args in (('post', '--bogus', state, draft), ('post', '--submit', state, draft, '--submit')):
        err = exits(go, *bad_args)
        assert 'post [--submit]' in err and 'does not exist' not in err and 'requires' not in err and 'changed since approval' not in err, (bad_args, err)
    assert not writes

    world(revs=[rev(1, 'ann', 'COMMENTED', 'looks good?')])
    go('gather', url, dest)
    write('=== summary\nAll good')
    code, text = submit_post()
    assert code == 0 and writes == ['addPullRequestReview', 'submitPullRequestReview'], writes
    assert reviews[-1]['state'] == 'COMMENTED' and reviews[-1]['body'] == f"All good\n\n<!-- round-seen: {rnd.load(state)['marker']} -->"
    assert rnd.load(state)['done']

    submit_full = '=== reply T1\nFixed\n=== summary\nDone\n=== description\nNew body\n=== log\n{"title": "a"}\n'
    for change in ('force push', 'forward push', 'close', 'merge'):
        open(log, 'w').close()
        world(one())
        go('gather', url, dest)
        write(submit_full)
        fail_on.append(change)
        code, text = submit_post()
        assert code == 1 and 'PR closed or head changed' in text, (change, text)
        assert 'without --submit' in text and 'discard' in text and 'Review left pending: run gather again' not in text, (change, text)
        if change == 'forward push':
            assert pr['headRefOid'] != fixed and rnd.still_on_pr(rnd.load(state), fixed, pr['headRefOid'])
        assert reviews[-1]['state'] == 'PENDING' and writes == ['addPullRequestReview', 'ThreadReply'], (change, writes)
        assert not open(log).read() and not rnd.load(state)['done'] and pr['body'] == 'Body'

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('submit refused')
    assert 'FORBIDDEN' in exits(submit_post) and rnd.all_staged(rnd.load(state))
    pr['state'] = 'MERGED'
    code, check_text = go('check', state, draft)
    assert code == 0 and '--submit' in check_text, check_text
    code, text = submit_post()
    assert code == 1 and 'NOT READY' in text and 'without --submit' in text and 'discard' in text and 'Review left pending: run gather again' not in text, text
    assert reviews[-1]['state'] == 'PENDING' and writes == ['addPullRequestReview', 'ThreadReply']
    assert not open(log).read() and not rnd.load(state)['done'] and pr['body'] == 'Body'
    pr['state'] = 'OPEN'
    pr['headRefOid'] = g('commit-tree', f'{fixed}^{{tree}}', '-p', fixed, '-m', 'forward-resume')
    assert rnd.still_on_pr(rnd.load(state), fixed, pr['headRefOid'])
    code, check_text = go('check', state, draft)
    assert code == 0 and '--submit' in check_text, check_text
    code, text = submit_post()
    assert code == 1 and 'NOT READY' in text and 'without --submit' in text and 'discard' in text and 'Review left pending: run gather again' not in text, text
    assert reviews[-1]['state'] == 'PENDING'
    assert writes == ['addPullRequestReview', 'ThreadReply'] and not open(log).read() and not rnd.load(state)['done']
    pr['headRefOid'] = fixed
    fail_on.append('close before submit')
    code, text = submit_post()
    assert code == 1 and 'PR closed or head changed' in text and 'without --submit' in text, text
    assert reviews[-1]['state'] == 'PENDING' and writes == ['addPullRequestReview', 'ThreadReply']
    assert not open(log).read() and not rnd.load(state)['done'] and pr['body'] == 'Body'

    for change in ('edited reply', 'missing', 'extra', 'pending body', 'wrong author'):
        open(log, 'w').close()
        world(one())
        go('gather', url, dest)
        write(submit_full)
        fail_on.append(change)
        code, text = submit_post()
        assert code == 1 and 'Nothing submitted' in text, (change, text)
        assert reviews[-1]['state'] == 'PENDING' and writes == ['addPullRequestReview', 'ThreadReply'], (change, writes)
        assert not open(log).read() and not rnd.load(state)['done'] and pr['body'] == 'Body'

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('correction')
    code, text = submit_post()
    assert code == 1 and 'left pending' in text, text
    assert reviews[-1]['state'] == 'PENDING' and writes == ['addPullRequestReview', 'ThreadReply']
    assert not open(log).read() and not rnd.load(state)['done'] and pr['body'] == 'Body'

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nDesc after refusal\n=== log\n{"title": "a"}\n')
    fail_on.append('submit refused')
    err = exits(submit_post)
    assert 'GitHub rejected the write' in err and 'FORBIDDEN' in err, err
    assert reviews[-1]['state'] == 'PENDING' and writes == ['addPullRequestReview', 'ThreadReply']
    assert not open(log).read() and not rnd.load(state)['done']
    code, text = submit_post()
    assert code == 0 and reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'Desc after refusal' and rnd.load(state)['done']
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest'], writes
    assert len(open(log).readlines()) == 1

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nDesc after timeout\n=== log\n{"title": "a"}\n')
    fail_on.append('lost submit')
    err = exits(submit_post)
    assert 'GitHub write outcome uncertain' in err and 'Inspect the review in GitHub' in err and 'unconfirmed replies' not in err, err
    assert 'rerun post --submit' in err, err
    assert reviews[-1]['state'] == 'COMMENTED' and rnd.load(state)['pending'] == reviews[-1]['node_id'] and not rnd.load(state)['done']
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'] and not open(log).read() and pr['body'] == 'Body'
    code, text = submit_post()
    assert code == 0 and pr['body'] == 'Desc after timeout' and rnd.load(state)['done'] and rnd.load(state)['pending'] is None
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest'], writes
    assert len(open(log).readlines()) == 1

    for lag_mode in ('lag review', 'omit review'):
        open(log, 'w').close()
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nDesc lag\n=== log\n{"title": "a"}\n')
        fail_on.append(lag_mode)
        node_reads.clear()
        sleeps.clear()
        code, text = submit_post()
        assert code == 0 and not fail_on, (lag_mode, text, fail_on)
        assert node_reads == [reviews[-1]['node_id']] and not sleeps, (lag_mode, node_reads, sleeps)
        assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']
        assert reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'Desc lag' and rnd.load(state)['done']
        assert len(open(log).readlines()) == 1

    for change in ('bad review body', 'still pending', 'pending with body', 'approved state', 'bad submitted reply', 'wrong submit author'):
        open(log, 'w').close()
        world(one())
        go('gather', url, dest)
        write(submit_full)
        fail_on.append(change)
        code, text = submit_post()
        assert code == 1 and 'NOT READY' in text, (change, text)
        assert 'rerun post --submit' in text, (change, text)
        assert not rnd.load(state)['done'] and rnd.load(state)['pending'] == reviews[-1]['node_id']
        assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], (change, writes)
        assert not open(log).read() and pr['body'] == 'Body'
        if change == 'approved state':
            code2, text2 = submit_post()
            assert code2 == 1 and 'NOT READY' in text2 and not rnd.load(state)['done'] and pr['body'] == 'Body', text2
            assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], writes
        elif change == 'wrong submit author':
            err2 = exits(submit_post)
            assert 'belongs to @ann' in err2 and not rnd.load(state)['done'] and pr['body'] == 'Body', err2
            assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], writes

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on += ['wrong submit author', 'lost submit']
    assert 'GitHub write outcome uncertain' in exits(submit_post)
    assert 'belongs to @ann' in exits(submit_post) and not rnd.load(state)['done'] and pr['body'] == 'Body'
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], writes

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('vanished review')
    code, text = submit_post()
    assert code == 1 and 'NOT READY' in text, text
    assert 'rerun post --submit' in text, text
    assert not rnd.load(state)['done'] and rnd.load(state)['pending']
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], writes
    assert not open(log).read() and pr['body'] == 'Body'

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    pr['body'] = 'Edited before post'
    code, text = submit_post()
    assert code == 1 and 'description changed on GitHub' in text and not writes
    assert not open(log).read() and not rnd.load(state)['done'] and pr['body'] == 'Edited before post'

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('submit refused')
    assert 'FORBIDDEN' in exits(submit_post)
    fail_on.append('edit desc before submit')
    for _ in range(2):  # changed right before the submit, then found changed at the start
        code, text = submit_post()
        assert code == 1 and 'Nothing submitted' in text and not fail_on, text
    assert reviews[-1]['state'] == 'PENDING' and writes == ['addPullRequestReview', 'ThreadReply']
    assert not open(log).read() and not rnd.load(state)['done'] and pr['body'] == 'Edited before submit'
    go('gather', url, dest)
    write(submit_full.replace('New body', 'Redone body'))
    code, text = submit_post()
    assert code == 0 and pr['body'] == 'Redone body' and rnd.load(state)['done'], text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('edit desc after submit')
    code, text = submit_post()
    assert code == 1 and 'description is NOT updated' in text and 'description changed on GitHub' in text, text
    assert reviews[-1]['state'] == 'COMMENTED' and writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview']
    assert len(open(log).readlines()) == 1 and not rnd.load(state)['done'] and pr['body'] == 'Edited on GitHub after submit'

    for trigger, expected_err in (('desc refused', 'GitHub rejected the write'), ('desc timeout unapplied', 'GitHub write outcome uncertain')):
        open(log, 'w').close()
        world(one())
        go('gather', url, dest)
        write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nRecovered desc\n=== log\n{"title": "a"}\n')
        fail_on.append(trigger)
        err = exits(submit_post)
        assert expected_err in err, (trigger, err)
        if trigger == 'desc timeout unapplied':
            assert 'PR description update outcome is uncertain' in err and 'unconfirmed replies' not in err, err
            assert 'rerun post --submit' in err, err
        assert reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'Body' and not rnd.load(state)['done']
        assert len(open(log).readlines()) == 1 and writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview']
        code, text = submit_post()
        assert code == 0 and pr['body'] == 'Recovered desc' and rnd.load(state)['done']
        assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']
        assert len(open(log).readlines()) == 1

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nApplied desc\n=== log\n{"title": "a"}\n')
    fail_on.append('desc timeout applied')
    err = exits(submit_post)
    assert 'GitHub write outcome uncertain' in err and 'PR description update outcome is uncertain' in err and 'unconfirmed replies' not in err, err
    assert 'rerun post --submit' in err, err
    assert pr['body'] == 'Applied desc' and not rnd.load(state)['done']
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']
    code, text = submit_post()
    assert code == 0 and writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']
    assert rnd.load(state)['done'] and pr['body'] == 'Applied desc' and len(open(log).readlines()) == 1

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nWanted desc\n=== log\n{"title": "a"}\n')
    fail_on.append('bad desc readback')
    code, text = submit_post()
    assert code == 1 and not rnd.load(state)['done'] and reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'Mismatched body on GitHub'
    assert 'rerun post --submit' in text, text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']
    assert len(open(log).readlines()) == 1

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nManual desc\n=== log\n{"title": "a"}\n')
    tok = token()
    code, text = go('post', state, draft, tok)
    assert code == 6 and 'PENDING:' in text and reviews[-1]['state'] == 'PENDING'
    assert writes == ['addPullRequestReview', 'ThreadReply'] and pr['body'] == 'Body' and not open(log).read() and not rnd.load(state)['done']
    reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
    code, text = go('post', state, draft, tok)
    assert code == 1 and 'description is NOT updated' in text and 'manually' in text
    assert writes == ['addPullRequestReview', 'ThreadReply'] and pr['body'] == 'Body' and not rnd.load(state)['done']

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nStale edit\n')
    tok = token()
    assert go('post', state, draft, tok)[0] == 6 and rnd.load(state)['pending']
    pr['body'] = 'Intervening GitHub edit'
    go('gather', url, dest)
    assert 'changed since approval' in exits(go, 'post', '--submit', state, draft, tok)
    assert pr['body'] == 'Intervening GitHub edit' and writes == ['addPullRequestReview', 'ThreadReply'] and not rnd.load(state)['done']

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nStale edit\n')
    tok = token()
    fail_on.append('edit desc after submit')
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'description changed on GitHub' in text and pr['body'] == 'Edited on GitHub after submit'
    go('gather', url, dest)
    assert 'changed since approval' in exits(go, 'post', '--submit', state, draft, tok)
    assert pr['body'] == 'Edited on GitHub after submit' and writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview']
    assert not rnd.load(state)['done']

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('forward after submit')
    code, text = submit_post()
    assert code == 1 and 'description is NOT updated' in text and 'differs from the approved commit' in text, text
    assert reviews[-1]['state'] == 'COMMENTED' and writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview']
    assert len(open(log).readlines()) == 1 and pr['body'] == 'Body' and not rnd.load(state)['done']

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('desc refused')
    assert 'GitHub rejected the write' in exits(submit_post)
    assert reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'Body' and not rnd.load(state)['done']
    c3 = commit('c3.txt', 'unpushed\n')
    code, check_text = go('check', state, draft)
    assert code == 0, check_text
    c3_tok = check_text.split('Approval token: ')[1].splitlines()[0]
    assert c3_tok.startswith(c3 + ':')
    code, text = go('post', '--submit', state, draft, c3_tok)
    assert code == 1 and 'description is NOT updated' in text and f'{c3} is not on the PR yet: push it first' in text, text
    assert pr['body'] == 'Body' and not rnd.load(state)['done'] and writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview']
    g('reset', '-q', '--hard', fixed)

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nFinished body\n=== log\n{"title": "a"}\n')
    tok = token()
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 0 and rnd.load(state)['done'] and pr['body'] == 'Finished body', text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']
    pr['body'] = 'Body'
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'already finished' in text and pr['body'] == 'Body', text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest']

    open(log, 'w').close()
    world(one(), two())
    go('gather', url, dest)
    write(both + '=== description\nNew body\n')
    tok = token()
    fail_on.append('denied')
    assert 'FORBIDDEN' in exits(go, 'post', '--submit', state, draft, tok)
    assert writes == ['addPullRequestReview', 'ThreadReply'] and set(rnd.load(state)['text']['ids']) == {'T1'}
    pr['headRefOid'] = g('commit-tree', f'{fixed}^{{tree}}', '-p', fixed, '-m', 'forward-partial')
    assert rnd.still_on_pr(rnd.load(state), fixed, pr['headRefOid'])
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'without --submit' in text, text
    assert writes == ['addPullRequestReview', 'ThreadReply'], writes
    assert set(rnd.load(state)['text']['ids']) == {'T1'} and reviews[-1]['state'] == 'PENDING' and pr['body'] == 'Body' and not rnd.load(state)['done']

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('desc refused')
    assert 'GitHub rejected the write' in exits(submit_post)
    assert reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'Body' and not rnd.load(state)['done']
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview']
    push_elsewhere()
    h2 = pr['headRefOid']
    code, check_text = go('check', state, draft)
    assert code == 0 and 'note:' in check_text and 'not in this branch' in check_text and '--submit' in check_text, check_text
    pre_tok = check_text.split('Approval token: ')[1].splitlines()[0]
    assert not pre_tok.startswith(h2 + ':') and pre_tok.startswith(fixed + ':'), pre_tok
    code, text = go('post', '--submit', state, draft, pre_tok)
    assert code == 1 and 'description is NOT updated' in text and 'differs from the approved commit' in text, text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], writes
    assert pr['body'] == 'Body' and not rnd.load(state)['done']
    code, gather_text = go('gather', url, dest)
    assert code == 0 and g('rev-parse', 'HEAD') == h2, gather_text
    code, text = go('post', '--submit', state, draft, pre_tok)
    assert code == 1 and 'description is NOT updated' in text and 'differs from the approved commit' in text, text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], writes
    assert pr['body'] == 'Body' and not rnd.load(state)['done']
    g('reset', '-q', '--hard', fixed)

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('desc refused')
    assert 'GitHub rejected the write' in exits(submit_post)
    assert reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'Body' and not rnd.load(state)['done']
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview']
    tok = token()
    assert tok.startswith(fixed + ':'), tok
    g('reset', '-q', '--hard', first)
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'description is NOT updated' in text and 'not in this branch' in text, text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], writes
    assert pr['body'] == 'Body' and not rnd.load(state)['done']
    g('reset', '-q', '--hard', fixed)

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    dash_draft = '-draft.md'
    try:
        with open(dash_draft, 'w') as f:
            f.write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nDash body\n')
        tok = go('check', state, dash_draft)[1].split('Approval token: ')[1].splitlines()[0]
        assert exits(go, 'post', '--submit', state, dash_draft, tok) and not writes
        assert exits(go, 'post', state, dash_draft, tok) and not writes
        assert 'requires' in exits(go, 'post', '--', state, dash_draft) and not writes
        assert exits(go, 'post', '--submit', '--', state, dash_draft, tok, '--submit') and not writes
        code, text = go('post', '--submit', '--', state, dash_draft, tok)
        assert code == 0 and reviews[-1]['state'] == 'COMMENTED' and pr['body'] == 'Dash body' and rnd.load(state)['done'], text
        assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview', 'updatePullRequest'], writes
    finally:
        os.unlink(dash_draft)

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    try:
        with open(dash_draft, 'w') as f:
            f.write('=== reply T1\nFixed\n=== summary\nDone\n')
        tok = go('check', state, dash_draft)[1].split('Approval token: ')[1].splitlines()[0]
        code, text = go('post', '--', state, dash_draft, tok)
        assert code == 6 and 'PENDING:' in text and reviews[-1]['state'] == 'PENDING', text
        assert writes == ['addPullRequestReview', 'ThreadReply'] and not rnd.load(state)['done'], writes
    finally:
        os.unlink(dash_draft)

    orig_lint = rnd.lint
    for change in ('body', 'state', 'head', 'already_matching'):
        open(log, 'w').close()
        world(one())
        go('gather', url, dest)
        write(submit_full)
        fired = []

        def mutating_lint(label, text, *extra, _change=change, _fired=fired):
            if label == 'description' and 'submitPullRequestReview' in writes and not _fired:
                _fired.append(True)
                if _change == 'body':
                    pr['body'] = 'Edited during lint'
                elif _change == 'state':
                    pr['state'] = 'CLOSED'
                elif _change == 'head':
                    pr['headRefOid'] = g('commit-tree', f'{fixed}^{{tree}}', '-p', fixed, '-m', 'during-lint')
                else:
                    pr['body'] = 'New body'
            return orig_lint(label, text, *extra)

        with patch.object(rnd, 'lint', side_effect=mutating_lint):
            code, text = submit_post()
        assert fired == [True], (change, fired)
        assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'], (change, writes)
        assert len(open(log).readlines()) == 1, change
        if change == 'already_matching':
            assert code == 0 and pr['body'] == 'New body' and rnd.load(state)['done'], (change, code, text)
        else:
            expected_body = 'Edited during lint' if change == 'body' else 'Body'
            assert code == 1 and 'PR state, head or description changed before writing' in text, (change, code, text)
            assert pr['body'] == expected_body and not rnd.load(state)['done'], (change, pr['body'])

    # Stage-only round cannot be upgraded to --submit (before or after gather/manual submission); discard clears it.
    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    tok = token()
    assert go('post', state, draft, tok)[0] == 6 and rnd.load(state)['stage_only'] is True
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'Stage-only' in text and writes == ['addPullRequestReview', 'ThreadReply'] and pr['body'] == 'Body', text
    go('gather', url, dest)
    assert rnd.load(state)['stage_only'] is True
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'Stage-only' in text and writes == ['addPullRequestReview', 'ThreadReply'] and pr['body'] == 'Body', text
    reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'Stage-only' in text and writes == ['addPullRequestReview', 'ThreadReply'] and pr['body'] == 'Body', text
    assert go('post', state, draft, tok)[0] == 1 and rnd.load(state)['stage_only'] is True

    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    tok = token()
    assert go('post', state, draft, tok)[0] == 6 and rnd.load(state)['stage_only'] is True
    reviews.pop()
    threads[0]['comments']['nodes'] = [c for c in threads[0]['comments']['nodes'] if c['author']['login'] != 'me']
    assert go('discard', state)[0] == 0 and not rnd.load(state).get('stage_only')
    go('gather', url, dest)
    code, text = submit_post()
    assert code == 0 and pr['body'] == 'New body' and rnd.load(state)['done'], text

    # A round staged before stage_only was saved counts as stage-only, also after another gather.
    for regather in (False, True):
        world(one())
        go('gather', url, dest)
        write(submit_full)
        tok = token()
        assert go('post', state, draft, tok)[0] == 6
        rnd.save(state, {k: v for k, v in rnd.load(state).items() if k != 'stage_only'})
        if regather:
            assert 'post --submit' not in go('gather', url, dest)[1]
        code, text = go('post', '--submit', state, draft, tok)
        assert code == 1 and 'Stage-only' in text and 'discard' in text and reviews[-1]['state'] == 'PENDING', text
    reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'Stage-only' in text and 'discard' not in text, text

    # A stage-only review submitted by hand stays stage-only when gather starts a new approval.
    world(one())
    go('gather', url, dest)
    write(submit_full)
    assert go('post', state, draft, token())[0] == 6
    reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
    pr['body'] = 'Edited on GitHub'
    go('gather', url, dest)
    write(submit_full.replace('New body', 'Redone body'))
    code, text = go('post', '--submit', state, draft, token())
    assert code == 1 and 'Stage-only' in text and pr['body'] == 'Edited on GitHub', text

    # So does one whose review the author submitted by hand, with the exact text, before the first plain post, and one
    # whose creation got no answer. Finishing it frees the next round.
    for stop in ('submit refused', 'lost id'):
        world(one())
        go('gather', url, dest)
        write(submit_full)
        tok = token()
        fail_on.append(stop)
        exits(go, 'post', '--submit', state, draft, tok)
        if stop == 'submit refused':
            reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
        assert not rnd.load(state)['stage_only']
        assert go('post', state, draft, tok)[0] == 1 and rnd.load(state)['stage_only']
        code, text = go('post', '--submit', state, draft, tok)
        assert code == 1 and 'Stage-only' in text and pr['body'] == 'Body', (stop, text)
        if stop == 'submit refused':
            pr['body'] = 'New body'
            assert go('post', state, draft, tok)[0] == 0
            threads[0]['comments']['nodes'].append(say(61, 'ann', 'not quite'))
            go('gather', url, dest)
            write(submit_full.replace('New body', 'Next body').replace('=== summary\n', '=== summary\nNext. '))
            code, text = go('post', '--submit', state, draft, token())
            assert code == 0 and pr['body'] == 'Next body', text

    # So does a round started with --submit once a plain post has taken it over, also when that post stops partway.
    for stops in (False, True):
        world(one(), two())
        go('gather', url, dest)
        write(both + '=== description\nNew body\n')
        tok = token()
        fail_on.append('denied' if stops else 'submit refused')
        assert 'FORBIDDEN' in exits(go, 'post', '--submit', state, draft, tok)
        if stops:
            fail_on.append('denied')
            assert 'FORBIDDEN' in exits(go, 'post', state, draft, tok)
        else:
            assert go('post', state, draft, tok)[0] == 6
        code, text = go('post', '--submit', state, draft, tok)
        assert code == 1 and 'Stage-only' in text and reviews[-1]['state'] == 'PENDING' and pr['body'] == 'Body', text

    # A stage-only round whose creation got no answer stays stage-only, also after another gather.
    for regather in (False, True):
        world(one())
        go('gather', url, dest)
        write(submit_full)
        tok = token()
        fail_on.append('addPullRequestReview')
        assert 'uncertain' in exits(go, 'post', state, draft, tok)
        if regather:
            go('gather', url, dest)
            tok = token()
        code, text = go('post', '--submit', state, draft, tok)
        assert code == 1 and 'Stage-only' in text and not writes and pr['body'] == 'Body', text

    # Nor does submitting it by hand unlock it: with other text (then accepted or followed by a new review) or as approved.
    for by_hand_body, then in (('My own words.', 'accept'), ('My own words.', 'new review'), (None, 'new review')):
        world(one())
        go('gather', url, dest)
        write(submit_full)
        tok = token()
        assert go('post', state, draft, tok)[0] == 6
        reviews[-1].update(state='COMMENTED', body=by_hand_body or rnd.load(state)['text']['review_body'])
        go('post', state, draft, tok)
        go('gather', url, dest)
        if then == 'accept':
            assert go('accept', state)[0] == 0
            write('=== summary\n(accepted)\n=== description\nNew body\n=== log\n{"title": "a"}\n')
        else:
            write('=== summary\nAnother review\n=== description\nNew body\n=== log\n{"title": "a"}\n')
        writes.clear()
        code, text = go('post', '--submit', state, draft, token())
        assert code == 1 and 'Stage-only' in text and not writes and pr['body'] == 'Body', (by_hand_body, then, text)

    # Discarding a second review does not unlock the first one, which was submitted by hand.
    rnd.save(state, {**rnd.load(state), 'pending': 'gone', 'by_hand': {'R1': {}}, 'stage_only': True})
    assert go('discard', state)[0] == 0 and rnd.load(state)['stage_only'] is True

    # The description changed after some replies were staged: the rest is not staged either.
    world(one(), two())
    go('gather', url, dest)
    write(both + '=== description\nNew body\n')
    tok = token()
    fail_on.append('denied')
    assert 'FORBIDDEN' in exits(go, 'post', '--submit', state, draft, tok)
    pr['body'] = 'Edited on GitHub'
    writes.clear()
    code, text = go('post', '--submit', state, draft, tok)
    assert code == 1 and 'description changed on GitHub' in text and not writes, text

    # Another gather does not make an old description draft current: it would undo somebody's edit.
    for stop in ('desc refused', 'edit desc before submit', 'before check'):
        world(one())
        go('gather', url, dest)
        write(submit_full)
        if stop == 'before check':
            pr['body'] = 'Their edit'
            assert go('check', state, draft)[0] == 1
        else:
            tok = token()
            fail_on.append(stop)
            if stop == 'desc refused':
                exits(go, 'post', '--submit', state, draft, tok)
            else:
                assert go('post', '--submit', state, draft, tok)[0] == 1
        pr['body'] = 'Their edit'
        go('gather', url, dest)
        go('check', state, draft)
        code, text = submit_post()
        assert code == 1 and 'description changed on GitHub' in text and pr['body'] == 'Their edit', (stop, text)
        write(submit_full.replace('New body', 'Their edit, and mine'))
        assert go('post', '--submit', state, draft, token())[0] == 0 and pr['body'] == 'Their edit, and mine', stop

    # A draft that check has not seen before the description changed: only gather can tell, and does.
    world(one())
    assert 'DESCRIPTION CHANGED' not in go('gather', url, dest)[1]
    pr['body'] = 'Their edit'
    assert 'DESCRIPTION CHANGED' in go('gather', url, dest)[1]
    assert 'DESCRIPTION CHANGED' not in go('gather', url, dest)[1]

    # gather offers --submit for a staged review only while the PR still has the head it was staged on.
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('submit refused')
    assert 'FORBIDDEN' in exits(submit_post) and 'post --submit' in go('gather', url, dest)[1]
    push_elsewhere()
    assert 'post --submit' not in go('gather', url, dest)[1]
    g('reset', '-q', '--hard', fixed)

    # check says when a round is Stage-only, before anyone is asked to approve a submit.
    world(one())
    go('gather', url, dest)
    write(submit_full)
    assert 'Stage-only' not in go('check', state, draft)[1]
    assert go('post', state, draft, token())[0] == 6
    assert 'Stage-only' in go('check', state, draft)[1]

    # A plain rerun after a failed description update does not lock out the approved --submit.
    world(one())
    go('gather', url, dest)
    write(submit_full)
    tok = token()
    fail_on.append('desc refused')
    assert 'GitHub rejected the write' in exits(go, 'post', '--submit', state, draft, tok)
    assert go('post', state, draft, tok)[0] == 1
    assert go('post', '--submit', state, draft, tok)[0] == 0 and pr['body'] == 'New body'

    # say_unfinished reflects post --submit for staged and submitted rounds.
    with contextlib.redirect_stdout(io.StringIO()) as shown:
        assert rnd.say_unfinished({'stage_only': False, 'pending': 'p', 'text': {'replies': {'T1': 'Fixed'}, 'summary': 'Done', 'ids': {'T1': 'c1'}}}, [])
        assert rnd.say_unfinished({'stage_only': False, 'submitted': {'text': {'replies': {}, 'summary': 'Done'}}}, [])
    msg = shown.getvalue()
    assert 'post --submit' in msg and 'Only a description the user settled themselves can go.' not in msg and 'Before you ask the author to submit it' not in msg, msg

    # Kill M1: CRLF/trailing-whitespace PR body difference preserves round_id across gather.
    open(log, 'w').close()
    world(one())
    pr['body'] = 'Body\n'
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('submit refused')
    assert 'FORBIDDEN' in exits(submit_post)
    rid_before = rnd.load(state)['round_id']
    pr['body'] = 'Body\r\n  '
    go('gather', url, dest)
    assert rnd.load(state)['round_id'] == rid_before

    # Kill M2: check omits unfetched-head --submit description note when description already matches PR body.
    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nBody\n')
    fail_on.append('submit refused')
    assert 'FORBIDDEN' in exits(submit_post)
    reviews[-1].update(state='COMMENTED', body=rnd.load(state)['text']['review_body'])
    assert go('post', '--submit', state, draft, token())[0] == 0
    push_elsewhere()
    code, check_text = go('check', state, draft)
    assert code == 0 and '--submit will refuse the description update' not in check_text, check_text
    g('reset', '-q', '--hard', fixed)

    # Kill M3: unflagged post on done=True with reverted PR body keeps manual description handoff instead of --submit replay block.
    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write('=== reply T1\nFixed\n=== summary\nDone\n=== description\nFinished body\n')
    tok = token()
    assert go('post', '--submit', state, draft, tok)[0] == 0 and rnd.load(state)['done']
    pr['body'] = 'Body'
    code, text = go('post', state, draft, tok)
    assert code == 1 and 'manually' in text and 'already finished' not in text, text

    # Kill M4: post --submit when approved_head is a descendant of PR head no longer in local HEAD says "differs", not "push it first".
    open(log, 'w').close()
    world(one())
    go('gather', url, dest)
    write(submit_full)
    fail_on.append('desc refused')
    assert 'GitHub rejected the write' in exits(submit_post)
    c_drop = commit('dropped.txt', 'dropped\n')
    code, check_text = go('check', state, draft)
    assert code == 0, check_text
    drop_tok = check_text.split('Approval token: ')[1].splitlines()[0]
    assert drop_tok.startswith(c_drop + ':')
    g('reset', '-q', '--hard', fixed)
    code, text = go('post', '--submit', state, draft, drop_tok)
    assert code == 1 and 'differs from the approved commit' in text and 'push it first' not in text, text
    assert writes == ['addPullRequestReview', 'ThreadReply', 'submitPullRequestReview'] and pr['body'] == 'Body'

    os.chdir('/')

print('ok')
