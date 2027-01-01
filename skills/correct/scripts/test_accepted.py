"""Tests for accepted.sh, and for the skills that search its output."""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / 'accepted.sh'
ROOT = SCRIPT.parents[3]
TRIAGE = ROOT / 'skills/triage-findings/SKILL.md'
FENCE = re.compile(r'^ *(`{3,}|~{3,})(.*)\n((?s:.*?))^ *\1[`~]* *$', re.MULTILINE)
SHELL = {'', 'bash', 'sh', 'shell', 'zsh', 'console'}
ROWS = [
    {'repo': 'api', 'target': 'PR #1', 'decision': 'applied', 'category': 'security', 'date': '2026-01-02',
     'title': 'bare: commit uses --no-verify'},
    {'repo': 'me/api', 'target': 'PR #2', 'decision': 'applied', 'title': 'owned: open( without encoding='},
    {'repo': 'other-org/api', 'target': 'PR #77', 'decision': 'applied', 'title': 'theirs: open( without encoding='},
    {'repo': 'me/api', 'pr': 3, 'ts': '2026-01-03', 'decision': 'fix', 'title': '',
     'finding': 'legacy: open( without encoding='},
    {'repo': 'api', 'target': 'PR #5', 'decision': 'rejected', 'title': 'rejected: open( without encoding='},
    {'repo': 'web', 'target': 'PR #6', 'decision': 'applied', 'title': 'elsewhere: open( without encoding='},
    {'repo': '', 'decision': 'applied', 'title': 'empty repo: open( without encoding='},
    {'decision': 'applied', 'title': 'no repo: open( without encoding='},
    {'repo': 'api', 'target': 'PR #7', 'decision': 'applied'},
]


def shell_blocks(text):
    return [body for _, info, body in FENCE.findall(text) if (info.split() or [''])[0].lower() in SHELL]


class Accepted(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home, self.bin = self.tmp / 'home', self.tmp / 'bin'
        (self.home / '.claude').mkdir(parents=True)
        self.log = self.home / '.claude/review-log.jsonl'
        self.log.write_text('\n'.join(map(json.dumps, ROWS)) + '\nnot json\n5\n')
        self.bin.mkdir()
        self.gh('echo me/api')
        self.env = {'HOME': str(self.home), 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'GIT_CONFIG_GLOBAL': os.devnull,
                    'GIT_CONFIG_SYSTEM': os.devnull}
        self.repo = self.tmp / 'api'
        self.git('init', '-q', str(self.repo), cwd=self.tmp)
        self.git('-c', 'user.name=t', '-c', 'user.email=t@example.test', 'commit', '-q', '--allow-empty', '-m', 'i')

    def gh(self, body):
        (self.bin / 'gh').write_text(f'#!/bin/sh\n{body}\n')
        (self.bin / 'gh').chmod(0o755)

    def git(self, *args, cwd=None):
        subprocess.run(['git', *args], cwd=cwd or self.repo, env=self.env, check=True, capture_output=True)

    def accepted(self, cwd=None):
        return subprocess.run(['bash', SCRIPT], cwd=cwd or self.repo, env=self.env, check=False,
                              capture_output=True, text=True)

    def starts(self, text):
        return [line.split('\t')[-1].split(':')[0] for line in text.splitlines()]

    def test_only_accepted_rows_of_this_repo(self):
        done = self.accepted()
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(self.starts(done.stdout), ['bare', 'owned', 'legacy'])
        self.assertIn('security\tapi\tPR #1\t2026-01-02\t', done.stdout)
        self.assertIn('\tme/api\t3\t2026-01-03\t', done.stdout)

    def test_linked_worktree_uses_the_main_checkout_name(self):
        self.git('worktree', 'add', '-q', '-b', 'feat', str(self.tmp / 'feat-wt'))
        self.assertEqual(self.starts(self.accepted(self.tmp / 'feat-wt').stdout), ['bare', 'owned', 'legacy'])

    def test_bare_layouts(self):
        for name in ('bare/api/.bare', 'git/api.git'):
            self.git('clone', '-q', '--bare', str(self.repo), str(self.tmp / name), cwd=self.tmp)
            self.assertEqual(self.starts(self.accepted(self.tmp / name).stdout), ['bare', 'owned', 'legacy'], name)

    def test_without_gh_only_the_bare_name_matches(self):
        self.gh('exit 1')
        done = self.accepted()
        self.assertEqual((done.returncode, self.starts(done.stdout)), (0, ['bare']))

    def test_fails_loudly(self):
        self.assertNotEqual(self.accepted(self.tmp).returncode, 0, 'outside a repo')
        self.log.unlink()
        self.assertNotEqual(self.accepted().returncode, 0, 'no log')

    def test_triage_search_reads_words_as_plain_text(self):
        section = TRIAGE.read_text().split('### Repeated mistakes')[1]
        block = shell_blocks(section)[0]
        self.assertIn('<word>\n<word>\n', block)
        self.assertIn('<correct dir>', block)
        block = block.replace('<correct dir>', str(ROOT / 'skills/correct'))
        # The last three are only in the category, repo and date columns.
        for word, want in (('open(', ['owned', 'legacy']), ('--no-verify', ['bare']), ("x'; touch PWNED; echo '", []),
                           ('security', []), ('api', []), ('2026', [])):
            code = block.replace('<word>\n<word>', f'{word}\nzzz')
            done = subprocess.run(['bash', '-c', code], cwd=self.repo, env=self.env, check=False,
                                  capture_output=True, text=True)
            self.assertEqual((self.starts(done.stdout), done.stderr), (want, ''), word)
        self.assertFalse((self.repo / 'PWNED').exists())

    def test_shell_blocks(self):
        text = '```\na\n```\nprose\n  ```console\n  b\n  ```\n```json\nc\n```\n````bash\n```\nd\n```\n````\n'
        self.assertEqual(shell_blocks(text), ['a\n', '  b\n', '```\nd\n```\n'])

    def test_no_skill_has_its_own_log_search(self):
        files = [f for d in ('skills', 'commands', 'agents', 'instructions') for f in (ROOT / d).rglob('*.md')]
        self.assertIn(TRIAGE, files)
        own = [str(f.relative_to(ROOT)) for f in files for block in shell_blocks(f.read_text())
               if 'review-log.jsonl' in block]
        self.assertEqual(own, [], 'use scripts/accepted.sh of the correct skill, which matches the repo and old rows')


if __name__ == '__main__':
    unittest.main()
