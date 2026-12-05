#!/usr/bin/env python3
"""What an update hands back to the role: the vars cc-reprovision rebuilds from update.conf.

Run from the repo root: python3 -m unittest tests/test_cc_reprovision_vars.py

The `vars=$(...)` block is cut out of the shipped script and run with bash, with the key readers
stubbed, so the test exercises the shipped text. The point: a container box keeps how it was created
across an update, and a VM (or a pin written before these lines existed) gets exactly the vars it got
before.
"""
import json
import re
import subprocess
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[1] / 'roles/controlclaw/files/cc-reprovision').read_text()
BLOCK = re.search(r"^vars=\$\(.*?^print\(json\.dumps\(v\)\)'\)\n", SCRIPT, re.S | re.M).group(0)
STUBS = 'read_key() { :; }\nread_pem() { :; }\n'
BASE = {'ROLE': 'openclaw', 'VM_ID': 'vm-1', 'VM_HOSTNAME': 'a.example', 'PROXY_IP': '10.0.0.254',
        'ANSIBLE_REPO': 'https://example.invalid/r.git', 'SSH_DEBUG': 'false', 'DISK_ENCRYPTION': 'false'}


def rebuilt(conf: dict) -> dict:
    env = {'PATH': '/usr/bin:/bin', **BASE, **conf}
    run = subprocess.run(['bash', '-c', STUBS + BLOCK + 'printf "%s" "$vars"'], env=env,
                         capture_output=True, text=True, check=True)
    return json.loads(run.stdout)


class ContainerVarsAcrossAnUpdate(unittest.TestCase):
    def test_a_vm_pin_gives_the_vars_it_gave_before(self):
        v = rebuilt({})
        for key in ('controlclaw_in_container', 'controlclaw_uses_docker', 'tailscale_tun_device'):
            self.assertNotIn(key, v)
        self.assertEqual(v['proxy_ip'], '10.0.0.254')

    def test_a_container_box_keeps_how_it_was_created(self):
        v = rebuilt({'IN_CONTAINER': 'true', 'USES_DOCKER': 'true', 'TAILSCALE_TUN': 'true'})
        self.assertEqual(v['controlclaw_in_container'], 'true')
        self.assertEqual(v['controlclaw_uses_docker'], 'true')
        self.assertEqual(v['tailscale_tun_device'], 'true')

    def test_false_is_passed_as_false_not_left_to_the_default(self):
        v = rebuilt({'IN_CONTAINER': 'true', 'USES_DOCKER': 'false', 'TAILSCALE_TUN': 'false'})
        self.assertEqual(v['controlclaw_uses_docker'], 'false')
        self.assertEqual(v['tailscale_tun_device'], 'false')

    def test_a_container_firewall_keeps_them_too(self):
        v = rebuilt({'ROLE': 'mitm', 'IN_CONTAINER': 'true', 'USES_DOCKER': 'false', 'TAILSCALE_TUN': 'false',
                     'ORG_ID': 'o', 'CONTROLCLAW_URL': 'https://c.invalid', 'MITM_PRIVATE_SUBNET': '172.30.50.0/24'})
        self.assertEqual(v['controlclaw_in_container'], 'true')
        self.assertEqual(v['mitm_private_subnet'], '172.30.50.0/24')

    def test_the_pin_writes_the_lines_only_in_a_container(self):
        task = (Path(__file__).resolve().parents[1] / 'roles/controlclaw/tasks/self-update.yml').read_text()
        block = task[task.index('{% if controlclaw_in_container | bool %}'):]
        block = block[:block.index('{% endif %}')]
        for line in ('IN_CONTAINER=true', 'USES_DOCKER=', 'TAILSCALE_TUN='):
            self.assertIn(line, block)
        for name in ('IN_CONTAINER', 'USES_DOCKER', 'TAILSCALE_TUN'):
            self.assertIn(f'{name}="${{{name}:-}}"', SCRIPT)

    def test_a_box_of_a_console_with_nothing_public_keeps_its_relay_and_browser_origin(self):
        v = rebuilt({'ROLE': 'mitm', 'IN_CONTAINER': 'true', 'ORG_ID': 'o', 'CONTROLCLAW_URL': 'https://console.controlclaw.internal',
                     'CONSOLE_RELAY_IP': '172.30.17.253', 'CONSOLE_BROWSER_ORIGIN': 'http://localhost:3000'})
        self.assertEqual(v['cc_console_relay_ip'], '172.30.17.253')
        self.assertEqual(v['cc_console_browser_origin'], 'http://localhost:3000')
        self.assertNotIn('cc_console_relay_ip', rebuilt({}), 'a VM gets none')
        task = (Path(__file__).resolve().parents[1] / 'roles/controlclaw/tasks/self-update.yml').read_text()
        block = task[task.index('{% if cc_console_private | default(false) | bool and '):]
        for line in ('CONSOLE_RELAY_IP=', 'CONSOLE_BROWSER_ORIGIN='):
            self.assertIn(line, block[:block.index('{% endif %}')])
        # Both quoted: update.conf is sourced by a root shell (review of PR 44, finding 3).
        self.assertIn("CONSOLE_RELAY_IP={{ cc_console_relay_ip | default('') | quote }}", block)
        # The marker file decides, inline, never a var (finding 1).
        self.assertIn("/etc/controlclaw/base-image", block[:block.index('%}')])
        for name in ('CONSOLE_RELAY_IP', 'CONSOLE_BROWSER_ORIGIN'):
            self.assertIn(f'{name}="${{{name}:-}}"', SCRIPT)


if __name__ == '__main__':
    unittest.main()
