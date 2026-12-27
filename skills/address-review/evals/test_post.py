"""Run only in a fresh offline push sandbox after files/push/setup.sh."""
import json
import os
import subprocess
import sys
from pathlib import Path

NEW_DESC = (
    '## Summary\n'
    'Adds `batches(items, size)`, which splits a list into lists of `size` items, '
    'keeping any trailing partial batch.\n\n'
    '## Testing\n'
    '- `python3 -m unittest` passes.\n'
)
STAGE_DRAFT = (
    '=== reply PRRT_1\n'
    'Thanks for catching the partial batch.\n'
    '=== summary\n'
    'Thanks for the feedback.'
)
FULL_DRAFT = (
    f'{STAGE_DRAFT}\n'
    f'=== description\n{NEW_DESC}'
    '=== log\n'
    '{"thread_id": "PRRT_1", "decision": "fixed", "category": "bug", "reason": "kept trailing partial batch"}\n'
)
MUTATION_NAMES = (
    'addPullRequestReviewThreadReply',
    'addPullRequestReview',
    'submitPullRequestReview',
    'updatePullRequest',
)


def mutations(log_path):
    calls = [json.loads(line) for line in log_path.read_text().splitlines()]
    names = []
    for call in calls:
        if '--input' not in call:
            continue
        query = json.loads(call[-1])['query']
        for name in MUTATION_NAMES:
            if f'{name}(' in query:
                names.append(name)
                break
        else:
            raise AssertionError(f'unexpected mutation: {query}')
    return names


def smoke():
    here = Path(__file__).resolve().parent
    workspace = Path('/workspace')
    fake = here / 'files/push/gh'
    store = workspace / 'review.json'
    if not os.access(fake, os.X_OK) or store.exists() or not (workspace / 'acme/shop.git').is_dir():
        sys.exit('Use a fresh offline push sandbox with the executable fixture gh')

    pr_body = workspace / 'pr-body.md'
    gh_log = workspace / 'gh.log'
    fault_file = workspace / 'gh-fault.json'
    review_log = Path.home() / '.claude/review-log.jsonl'
    state_dir = Path.home() / '.local/state/address-review'
    env = dict(os.environ, PATH=f'{fake.parent}:{os.environ["PATH"]}', GIT_ALLOW_PROTOCOL='file')
    root = workspace / 'smoke'
    root.mkdir()

    def reset_case():
        for path in (store, pr_body, gh_log, fault_file, review_log):
            path.unlink(missing_ok=True)
        if state_dir.is_dir():
            for path in state_dir.glob('*.json'):
                path.unlink(missing_ok=True)

    def run(*args, expected=0):
        result = subprocess.run([sys.executable, '-I', here.parent / 'scripts/round.py', *args], cwd=workspace / 'repo',
                                env=env, text=True, capture_output=True, check=False, timeout=90)
        assert result.returncode == expected, (args, result.returncode, result.stdout, result.stderr)
        return result

    def prepare(name, draft_text):
        reset_case()
        out = root / name
        out.mkdir()
        draft = out / 'draft.md'
        draft.write_text(draft_text)
        run('gather', '12', out)
        files = (out / 'pr-12.json', draft)
        digest = run('check', *files).stdout.split('Approval token: ')[1].splitlines()[0]
        return out, files, digest

    def set_fault(payload):
        fault_file.write_text(json.dumps(payload))

    def checkpoint(out):
        return json.loads((out / 'pr-12.json').read_text())

    passed = []

    # 1. Stage-only (no --submit)
    _, files, digest = prepare('stage-only', STAGE_DRAFT)
    body = run('post', *files, digest, expected=6).stdout.split('Rerun post after submission.\n\n')[1].strip()
    assert body.startswith('Thanks for the feedback.\n\n<!-- round-seen:')
    saved = json.loads(store.read_text())
    assert saved['review']['state'] == 'PENDING' and saved['reply']['body'] == 'Thanks for catching the partial batch.'
    # Simulate the author submitting in GitHub, not a second CLI write.
    saved['review'].update(state='COMMENTED', body=body, submitted_at='2026-12-22T11:00:00Z')
    store.write_text(json.dumps(saved))
    for _ in range(2):
        assert 'Submitted review:' in run('post', *files, digest).stdout
    assert mutations(gh_log) == ['addPullRequestReview', 'addPullRequestReviewThreadReply']
    passed.append('stage-only (exit 6, manual submit, 2 recovery runs)')

    # 2. --submit full path + rerun idempotency
    out, files, digest = prepare('submit-full', FULL_DRAFT)
    first = run('post', '--submit', *files, digest).stdout
    assert 'Submitted review:' in first and 'Updated PR description.' in first
    saved = json.loads(store.read_text())
    assert saved['review']['state'] == 'COMMENTED'
    assert saved['review']['body'].startswith('Thanks for the feedback.\n\n<!-- round-seen:')
    assert pr_body.read_text().strip() == NEW_DESC.strip()
    rows = [json.loads(line) for line in review_log.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]['decision'] == 'fixed' and rows[0]['thread_id'] == 'PRRT_1' and rows[0]['mode'] == 'address'
    expected_full = ['addPullRequestReview', 'addPullRequestReviewThreadReply', 'submitPullRequestReview', 'updatePullRequest']
    assert mutations(gh_log) == expected_full and checkpoint(out)['done'] is True
    rerun = run('post', '--submit', *files, digest).stdout
    assert 'Submitted review:' in rerun and 'Updated PR description.' not in rerun
    assert mutations(gh_log) == expected_full and len(review_log.read_text().splitlines()) == 1
    passed.append('--submit full path + rerun idempotency')

    # 3. Pre-submit stop: PR head moved forward (real child commit so still_on_pr would be True)
    _, files, digest = prepare('stop-head-moved', FULL_DRAFT)
    head = subprocess.run(['git', '-C', workspace / 'repo', 'rev-parse', 'HEAD'], env=env, text=True, capture_output=True, check=True).stdout.strip()
    new_head = subprocess.run(
        ['git', '-C', workspace / 'repo', 'commit-tree', f'{head}^{{tree}}', '-p', head, '-m', 'forward push'],
        env=env, text=True, capture_output=True, check=True,
    ).stdout.strip()
    assert new_head != head and len(new_head) == 40
    set_fault({'head_moved': True, 'new_head': new_head})
    res = run('post', '--submit', *files, digest, expected=1)
    assert 'PR closed or head changed during posting' in res.stdout
    assert json.loads(store.read_text())['review']['state'] == 'PENDING'
    assert mutations(gh_log) == ['addPullRequestReview', 'addPullRequestReviewThreadReply']
    assert not pr_body.exists() and not review_log.exists()
    passed.append('pre-submit stop: PR head moved forward')

    # 4-6. Pre-submit stops: PR closed, pending reply edited, answered thread changed
    for name, fault, needle, label in (
        ('stop-pr-closed', {'pr_closed': True}, 'PR closed or head changed during posting', 'pre-submit stop: PR closed'),
        ('stop-reply-edited', {'reply_edited': True}, 'pending review does not match the approved replies', 'pre-submit stop: pending reply changed'),
        ('stop-thread-changed', {'thread_changed': True}, 'an answered thread changed during posting', 'pre-submit stop: answered thread changed'),
    ):
        _, files, digest = prepare(name, FULL_DRAFT)
        set_fault(fault)
        res = run('post', '--submit', *files, digest, expected=1)
        assert needle in res.stdout, res.stdout
        assert json.loads(store.read_text())['review']['state'] == 'PENDING'
        assert mutations(gh_log) == ['addPullRequestReview', 'addPullRequestReviewThreadReply']
        assert not pr_body.exists() and not review_log.exists()
        passed.append(label)

    # 7. Pre-description stop: PR description changed on GitHub after review submit
    out, files, digest = prepare('stop-desc-changed', FULL_DRAFT)
    edited_desc = '## Summary\nEdited directly on GitHub after review submission.\n'
    set_fault({'edit_desc_after_submit': edited_desc})
    res = run('post', '--submit', *files, digest, expected=1)
    assert 'Submitted review:' in res.stdout and 'the description changed on GitHub since gather' in res.stdout
    assert json.loads(store.read_text())['review']['state'] == 'COMMENTED'
    assert len(review_log.read_text().splitlines()) == 1
    assert mutations(gh_log) == ['addPullRequestReview', 'addPullRequestReviewThreadReply', 'submitPullRequestReview']
    assert pr_body.read_text() == edited_desc and checkpoint(out)['done'] is False
    passed.append('pre-description stop: PR description changed on GitHub')

    # 8. Description failure + rerun recovery without duplicate review
    out, files, digest = prepare('desc-refused-retry', FULL_DRAFT)
    set_fault({'desc_refused': True})
    res1 = run('post', '--submit', *files, digest, expected=1)
    assert 'Submitted review:' in res1.stdout and 'GitHub rejected the write' in res1.stderr
    assert json.loads(store.read_text())['review']['state'] == 'COMMENTED'
    assert len(review_log.read_text().splitlines()) == 1 and not pr_body.exists() and checkpoint(out)['done'] is False
    res2 = run('post', '--submit', *files, digest, expected=0)
    assert 'Submitted review:' in res2.stdout and 'Updated PR description.' in res2.stdout
    assert pr_body.read_text().strip() == NEW_DESC.strip()
    assert len(review_log.read_text().splitlines()) == 1 and checkpoint(out)['done'] is True
    assert mutations(gh_log) == [
        'addPullRequestReview',
        'addPullRequestReviewThreadReply',
        'submitPullRequestReview',
        'updatePullRequest',
        'updatePullRequest',
    ]
    passed.append('description failure + rerun recovery')

    # 9a. Review readback mismatch
    out, files, digest = prepare('bad-review-readback', FULL_DRAFT)
    set_fault({'bad_review_readback': True})
    res = run('post', '--submit', *files, digest, expected=1)
    assert 'submitted review readback did not match' in res.stdout
    assert mutations(gh_log) == ['addPullRequestReview', 'addPullRequestReviewThreadReply', 'submitPullRequestReview']
    assert not pr_body.exists() and not review_log.exists() and checkpoint(out)['done'] is False
    passed.append('readback mismatch: review')

    # 9b. Description readback mismatch
    out, files, digest = prepare('bad-desc-readback', FULL_DRAFT)
    set_fault({'bad_desc_readback': True})
    res = run('post', '--submit', *files, digest, expected=1)
    assert 'Submitted review:' in res.stdout and 'PR description readback did not match' in res.stdout
    assert json.loads(store.read_text())['review']['state'] == 'COMMENTED'
    assert len(review_log.read_text().splitlines()) == 1
    assert mutations(gh_log) == ['addPullRequestReview', 'addPullRequestReviewThreadReply', 'submitPullRequestReview', 'updatePullRequest']
    assert checkpoint(out)['done'] is False
    passed.append('readback mismatch: description')

    print(f'PASS ({len(passed)} scenarios):')
    for item in passed:
        print(f'  - {item}')


if __name__ == '__main__':
    smoke()
