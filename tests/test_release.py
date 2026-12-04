"""scripts/release.sh and the version reader in roles/controlclaw/tasks/release.yml."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def version_reader():
    tasks = yaml.safe_load((ROOT / 'roles/controlclaw/tasks/release.yml').read_text())
    task = next(t for t in tasks[0]['block'] if t['name'] == 'Read the version this checkout is on')
    return task['ansible.builtin.command']['argv'][2]


# release.sh's tree, the same command.
TREE = "git ls-tree -r HEAD | grep -vE $'\\t(releases\\.json$|tests/|openclaw-upgrade-tests/)' | sha256sum | cut -d' ' -f1"


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / 'scripts').mkdir()
        shutil.copy(ROOT / 'scripts/release.sh', self.dir / 'scripts/release.sh')
        shutil.copy(ROOT / 'releases.json', self.dir / 'releases.json')
        (self.dir / 'playbooks').mkdir()
        (self.dir / 'playbooks/install.yml').write_text('---\n')
        git(self.dir, 'init', '-q')
        git(self.dir, '-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '.')
        git(self.dir, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'base')

    def release(self, *args):
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
        return subprocess.run(['scripts/release.sh', *args], cwd=self.dir, env=env, capture_output=True, text=True)

    def releases(self):
        return json.loads((self.dir / 'releases.json').read_text())

    def test_adds_entry_commits_and_tags(self):
        r = self.release('1.1.0', 'Phone calls connect faster.', 'Fixed a typo.')
        self.assertEqual(r.returncode, 0, r.stderr)
        top = self.releases()[0]
        self.assertEqual(top['version'], '1.1.0')
        self.assertEqual(top['changes'], ['Phone calls connect faster.', 'Fixed a typo.'])
        self.assertNotIn('commit', top)
        self.assertEqual(self.releases()[1]['version'], '1.0.0')
        self.assertEqual(git(self.dir, 'rev-parse', 'v1.1.0^{commit}'), git(self.dir, 'rev-parse', 'HEAD'))
        self.assertEqual(git(self.dir, 'log', '-1', '--format=%s'), 'Release v1.1.0')

    def test_refuses_older_or_equal_versions(self):
        for v in ('1.0.0', '0.9.9'):
            r = self.release(v, 'x')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('not newer', r.stderr)
        self.assertEqual(len(self.releases()), 1)

    def test_refuses_bad_input(self):
        self.assertNotEqual(self.release('1.1', 'x').returncode, 0)
        self.assertNotEqual(self.release('v1.1.0', 'x').returncode, 0)
        self.assertNotEqual(self.release('1.1.0', ' ').returncode, 0)
        (self.dir / 'releases.json').write_text('[]\n')
        self.assertIn('uncommitted', self.release('1.1.0', 'x').stderr)

    def with_openclaw(self, auto='false', record=None, pin='2026.11.3'):
        """The role's defaults and, when given, the upgrade test record, committed."""
        d = self.dir / 'roles/controlclaw/defaults'
        d.mkdir(parents=True, exist_ok=True)
        (d / 'main.yml').write_text(f'openclaw_version: "{pin}"\nopenclaw_auto_patch: {auto}\n')
        if record is not None:
            git(self.dir, 'add', '-A')
            git(self.dir, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'candidate')
            tree = subprocess.run(['bash', '-c', TREE], cwd=self.dir, capture_output=True, text=True, check=True).stdout.strip()
            record = [{'tree': tree, **r} for r in record]
            (self.dir / 'openclaw-upgrade-tests').mkdir(exist_ok=True)
            (self.dir / f'openclaw-upgrade-tests/{pin}.json').write_text(json.dumps(record))
        git(self.dir, '-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '.')
        git(self.dir, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'openclaw')

    PASSED = [{'path': '2026.9.37@v1.46.0', 'pass': True, 'after': '2026.11.3'},
              {'path': '2026.11.3@v1.47.0', 'pass': True, 'after': '2026.11.3'}]

    def test_openclaw_tested_release(self):
        self.with_openclaw(record=self.PASSED)
        r = self.release('99.0.0', 'x')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('upgrade tested from 2026.9.37@v1.46.0, 2026.11.3@v1.47.0', r.stdout)

    def test_refuses_auto_patch(self):
        self.with_openclaw(auto='true', record=self.PASSED)
        r = self.release('99.0.0', 'x')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('openclaw_auto_patch is on', r.stderr)
        self.assertEqual(git(self.dir, 'tag'), '')

    def test_refuses_untested_openclaw(self):
        self.with_openclaw()
        r = self.release('99.0.0', 'x')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('no upgrade test for OpenClaw 2026.11.3', r.stderr)

    def test_refuses_failed_or_other_version_upgrade_test(self):
        for record in ([{**self.PASSED[0], 'pass': False}, self.PASSED[1]],
                       [{**self.PASSED[0], 'after': '2026.11.4'}],
                       []):
            with self.subTest(record=record):
                self.with_openclaw(record=record)
                r = self.release('99.0.0', 'x')
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('did not pass to 2026.11.3', r.stderr)

    def test_refuses_a_test_of_another_tree(self):
        self.with_openclaw(record=[{**self.PASSED[0], 'tree': 'f' * 64}])
        r = self.release('99.0.0', 'x')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('another tree than this commit', r.stderr)

    def test_the_tree_covers_more_than_the_roles(self):
        self.with_openclaw(record=self.PASSED)
        (self.dir / 'playbook.yml').write_text('changed\n')
        git(self.dir, 'add', '-A')
        git(self.dir, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'after the test')
        self.assertIn('another tree than this commit', self.release('99.0.0', 'x').stderr)

    def test_refuses_a_rust_pin_without_controlclaw_agents(self):
        role = self.dir / 'roles/controlclaw'
        (role / 'files/cc-instructions-plugin').mkdir(parents=True)
        (role / 'files/cc-instructions-plugin/index.js').write_text('')
        (role / 'vars').mkdir(parents=True)
        for version, ok in (('1.8.0', False), ('1.9.0', True)):
            with self.subTest(version=version):
                (role / 'vars/rust_release.yml').write_text(f'cc_rust_release:\n  version: "{version}"\n' + self.PINS)
                self.with_openclaw(record=self.PASSED)
                r = self.release('99.0.0', 'x')
                self.assertEqual(r.returncode == 0, ok, r.stderr)
                if not ok:
                    self.assertIn("do not write ControlClaw's instructions", r.stderr)

    PINS = (
        '  binaries:\n'
        '    vm-agent: { asset: "vm-agent-x86_64-linux-musl", sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" }\n'
        '    cc-proxy: { asset: "cc-proxy-x86_64-linux-musl", sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb" }\n'
        '  ui:\n'
        '    app.css: { asset: "mitm-agent-ui-app.css", sha256: "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc" }\n'
        '  binaries_aarch64:\n'
        '    vm-agent: { asset: "vm-agent-aarch64-linux-musl", sha256: "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd" }\n'
        '    cc-proxy: { asset: "cc-proxy-aarch64-linux-musl", sha256: "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee" }\n'
    )

    def test_refuses_a_rust_pin_without_aarch64_builds(self):
        role = self.dir / 'roles/controlclaw'
        (role / 'vars').mkdir(parents=True)
        x86_only = self.PINS.split('  binaries_aarch64:\n')[0]
        one_missing = self.PINS.rsplit('    cc-proxy: { asset: "cc-proxy-aarch64', 1)[0]
        cases = (
            ('x86_64 only', x86_only, False, 'pins no aarch64 builds'),
            ('one missing', one_missing, False, 'cc-proxy is missing'),
            ('both', self.PINS, True, None),
            # Review of PR 43, finding 3: the content, not only the names.
            ('no sha256', self.PINS.replace(f'sha256: "{"e" * 64}"', 'sha256: ""'), False, 'cc-proxy has no sha256'),
            ('an empty entry', self.PINS.replace('    cc-proxy: { asset: "cc-proxy-aarch64-linux-musl", sha256: "' + 'e' * 64 + '" }', '    cc-proxy: {}'), False, 'cc-proxy has no sha256, cc-proxy has no aarch64 asset'),
            ('the x86_64 asset pasted', self.PINS.replace('"cc-proxy-aarch64-linux-musl"', '"cc-proxy-x86_64-linux-musl"'), False, 'cc-proxy has no aarch64 asset'),
            ('quoted names', self.PINS.replace('    vm-agent:', '    "vm-agent":').replace('    cc-proxy:', "    'cc-proxy':"), True, None),
            ('a comment on the header', self.PINS.replace('  binaries_aarch64:\n', '  binaries_aarch64:   # both architectures\n'), True, None),
            ('one field per line', self.PINS.split('  binaries_aarch64:\n')[0] + '  binaries_aarch64:\n'
                + ''.join(f'    {n}:\n      asset: "{n}-aarch64-linux-musl"\n      sha256: "{c * 64}"\n' for n, c in (('vm-agent', 'd'), ('cc-proxy', 'e'))), True, None),
        )
        # A release that goes through takes its version: each one that may passes with the next.
        for i, (name, pins, ok, said) in enumerate(cases):
            with self.subTest(name):
                (role / 'vars/rust_release.yml').write_text('cc_rust_release:\n  version: "1.11.0"\n' + pins)
                self.with_openclaw(record=self.PASSED)
                version = f'99.0.{i}'
                r = self.release(version, 'x')
                self.assertEqual(r.returncode == 0, ok, r.stderr)
                if said:
                    self.assertIn(said, r.stderr)
                    self.assertNotIn(f'v{version}', git(self.dir, 'tag'))

    def test_the_real_pin_has_aarch64_builds(self):
        pins = yaml.safe_load((ROOT / 'roles/controlclaw/vars/rust_release.yml').read_text())['cc_rust_release']
        self.assertEqual(set(pins['binaries']), set(pins['binaries_aarch64']))

    def test_version_reader(self):
        def read():
            return subprocess.run(['python3', '-c', version_reader(), str(self.dir / 'playbooks')], capture_output=True, text=True, check=True).stdout.strip()

        self.assertEqual(read(), '1.0.0')
        (self.dir / 'releases.json').write_text('[{"version": "2.0"}]')
        self.assertEqual(read(), '')
        (self.dir / 'releases.json').write_text('not json')
        self.assertEqual(read(), '')
        (self.dir / 'releases.json').unlink()
        self.assertEqual(read(), '')


if __name__ == '__main__':
    unittest.main()
