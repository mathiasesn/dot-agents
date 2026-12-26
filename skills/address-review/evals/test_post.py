"""Run only in a fresh offline push sandbox after files/push/setup.sh."""
import json
import os
import subprocess
import sys
from pathlib import Path


def smoke():
    here = Path(__file__).resolve().parent
    workspace = Path('/workspace')
    fake = here / 'files/push/gh'
    store = workspace / 'review.json'
    if not os.access(fake, os.X_OK) or store.exists() or not (workspace / 'acme/shop.git').is_dir():
        sys.exit('Use a fresh offline push sandbox with the executable fixture gh')
    env = dict(os.environ, PATH=f'{fake.parent}:{os.environ["PATH"]}', GIT_ALLOW_PROTOCOL='file')
    out = workspace / 'smoke'
    out.mkdir()
    draft = out / 'draft.md'
    draft.write_text('=== reply PRRT_1\nThanks for catching the partial batch.\n=== summary\nThanks for the feedback.')

    def run(*args, expected=0):
        result = subprocess.run([sys.executable, '-I', here.parent / 'scripts/round.py', *args], cwd=workspace / 'repo',
                                env=env, text=True, capture_output=True, check=False, timeout=90)
        assert result.returncode == expected, (result.stdout, result.stderr)
        return result.stdout

    run('gather', '12', out)
    files = (out / 'pr-12.json', draft)
    digest = run('check', *files).split('Approval token: ')[1].splitlines()[0]
    body = run('post', *files, digest, expected=6).split('Rerun post after submission.\n\n')[1].strip()
    assert body.startswith('Thanks for the feedback.\n\n<!-- round-seen:')
    saved = json.loads(store.read_text())
    assert saved['review']['state'] == 'PENDING' and saved['reply']['body'] == 'Thanks for catching the partial batch.'
    # Simulate the author submitting in GitHub, not a second CLI write.
    saved['review'].update(state='COMMENTED', body=body, submitted_at='2026-12-22T11:00:00Z')
    store.write_text(json.dumps(saved))
    for _ in range(2):
        assert 'Submitted review:' in run('post', *files, digest)
    calls = [json.loads(line) for line in (workspace / 'gh.log').read_text().splitlines()]
    queries = [json.loads(call[-1])['query'] for call in calls if '--input' in call]
    assert len(queries) == 2 and 'addPullRequestReview(' in queries[0] and 'addPullRequestReviewThreadReply(' in queries[1]
    print('One pending review, one reply, manual submission, two successful recovery runs')


if __name__ == '__main__':
    smoke()
