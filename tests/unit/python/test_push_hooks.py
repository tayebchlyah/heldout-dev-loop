"""Both git-guard.sh copies on `devloop.py push`: a subagent is denied the lease form, the plain form passes."""

from __future__ import annotations

import unittest

from support import GuardRepo

KIT = "python3 .agents/skills/dev-loop/scripts/devloop.py"
HARNESSES = ("claude", "codex")


class DevloopPushHookTests(GuardRepo, unittest.TestCase):
    def assert_decision(self, command: str, decision: str, **extra: str) -> None:
        for harness in HARNESSES:
            with self.subTest(command=command, harness=harness):
                got, reason, _ = self.guard(harness, command, **extra)
                self.assertEqual(got, decision, reason)
                if decision == "deny":
                    self.assertIn("Push from the main session", reason)

    def test_a_subagent_lease_push_is_denied(self) -> None:
        self.assert_decision(f"{KIT} push --lease", "deny", agent_id="a1")

    def test_lease_spellings_are_denied_to_a_subagent(self) -> None:
        for command in ("python3 skill/scripts/devloop.py push --lease", f"{KIT} push --repo . --lease",
                        f"{KIT} push --le", "python3 -I .agents/skills/dev-loop/scripts/devloop.py push --lease"):
            self.assert_decision(command, "deny", agent_id="a1")

    def test_wrapped_lease_pushes_are_denied_to_a_subagent(self) -> None:
        for command in (f"cd /tmp && {KIT} push --lease", f"{KIT} push --lease 2>&1 | tail -5",
                        f'sh -c "{KIT} push --lease"', f'{KIT} push --lease "'):
            self.assert_decision(command, "deny", agent_id="a1")

    def test_the_main_session_lease_push_passes(self) -> None:
        self.assert_decision(f"{KIT} push --lease", "allow")

    def test_a_subagent_plain_push_passes(self) -> None:
        for command in (f"{KIT} push", f"{KIT} push --repo ."):
            self.assert_decision(command, "allow", agent_id="a1")

    def test_a_read_of_the_command_passes(self) -> None:
        self.assert_decision('grep -n "devloop.py push --lease" notes.md', "allow", agent_id="a1")


if __name__ == "__main__":
    unittest.main()
