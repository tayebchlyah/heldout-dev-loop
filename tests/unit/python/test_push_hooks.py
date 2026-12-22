"""Both git-guard.sh copies on `devloop.py push`: a subagent is denied the lease form, the plain form passes."""

from __future__ import annotations

import os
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

    def test_lease_spellings_are_denied_to_a_subagent(self) -> None:
        for command in ("python3 skill/scripts/devloop.py push --lease", f"{KIT} push --repo . --lease"):
            self.assert_decision(command, "deny", agent_id="a1")

    def test_abbreviated_and_flagged_lease_spellings_are_denied_to_a_subagent(self) -> None:
        self.assert_decision(f"{KIT} push --le", "deny", agent_id="a1")

    def test_a_flagged_interpreter_lease_push_is_denied_to_a_subagent(self) -> None:
        self.assert_decision("python3 -I .agents/skills/dev-loop/scripts/devloop.py push --lease", "deny", agent_id="a1")

    def test_wrapped_lease_pushes_are_denied_to_a_subagent(self) -> None:
        for command in (f"cd /tmp && {KIT} push --lease", f"{KIT} push --lease 2>&1 | tail -5"):
            self.assert_decision(command, "deny", agent_id="a1")

    def test_a_shell_string_or_open_quote_lease_push_is_denied_to_a_subagent(self) -> None:
        for command in (f'sh -c "{KIT} push --lease"', f'{KIT} push --lease "'):
            self.assert_decision(command, "deny", agent_id="a1")

    def test_a_disguised_devloop_name_is_denied_to_a_subagent(self) -> None:
        script = ".agents/skills/dev-loop/scripts"
        for command in (f"python3 {script}/devl''oop.py push --lease", f"python3 {script}/d*.py push --lease",
                        f"p=push; python3 {script}/devloop.py $p --lease"):
            self.assert_decision(command, "deny", agent_id="a1")

    def test_a_lease_fed_by_a_wrapper_or_expansion_is_denied_to_a_subagent(self) -> None:
        for command in (f"echo --lease | xargs {KIT} push",
                        f"find . -maxdepth 0 -exec {KIT} push --lease \\;", f"{KIT} push ${{L:---lease}}"):
            self.assert_decision(command, "deny", agent_id="a1")

    def test_a_lease_in_a_quoted_capture_is_denied_to_a_subagent(self) -> None:
        for command in (f'OUT="$({KIT} push --lease)"', f'echo "$({KIT} push \\\n --lease)"', f"env -S '{KIT} push --lease'",
                        f"X=1 env -S '{KIT} push --lease'", f"sudo env -S '{KIT} push --lease'", f"bash -c 'OUT=\"$({KIT} push --lease)\"'"):
            self.assert_decision(command, "deny", agent_id="a1")
        for command in (f'OUT="$({KIT} push)"', 'env X=1 git commit -m "Deny devloop push --lease to a subagent"'):
            self.assert_decision(command, "allow", agent_id="a1")

    def test_a_quoted_mention_of_the_command_passes_for_a_subagent(self) -> None:
        self.assert_decision('git commit -m "🔒(guard) #412: Deny devloop push --lease to a subagent"', "allow", agent_id="a1")

    def test_a_sed_print_of_the_command_passes_for_a_subagent(self) -> None:
        self.assert_decision("sed -n '/push --lease/p' notes.md", "allow", agent_id="a1")

    def test_a_git_log_grep_of_the_command_passes_for_a_subagent(self) -> None:
        self.assert_decision('git log --oneline --grep "devloop.py push --lease"', "allow", agent_id="a1")

    def test_a_build_child_ask_is_a_deny_and_a_main_session_ask_stays(self) -> None:
        env = {**os.environ, "DEVLOOP_BUILD_CHILD": "1"}
        decision, reason, _ = self.guard("claude", "git push origin main", env=env)
        self.assertEqual(decision, "deny")
        self.assertIn("build child", reason)
        self.assertIn("Global rule: a push to main or master", reason)
        decision, _, _ = self.guard("claude", "git push origin main")
        self.assertEqual(decision, "ask")
        decision, reason, _ = self.guard("claude", "git push origin main", env=env, agent_id="a1")
        self.assertIn("a subagent cannot ask", reason)

    def test_the_main_session_lease_push_passes(self) -> None:
        self.assert_decision(f"{KIT} push --lease", "allow")

    def test_a_subagent_plain_push_passes(self) -> None:
        for command in (f"{KIT} push", f"{KIT} push --repo ."):
            self.assert_decision(command, "allow", agent_id="a1")

    def test_a_read_of_the_command_passes(self) -> None:
        self.assert_decision('grep -n "devloop.py push --lease" notes.md', "allow", agent_id="a1")


if __name__ == "__main__":
    unittest.main()
