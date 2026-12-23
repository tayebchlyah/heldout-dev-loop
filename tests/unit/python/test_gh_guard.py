"""The gh rule of both git-guard.sh copies: gh writes ask, reads and gh as text run."""

from __future__ import annotations

import os
import re
import unittest

from support import PACKAGE_ROOT, GuardRepo

CANNOT = "a gh command the guard cannot read"


class GhGuardTests(GuardRepo, unittest.TestCase):
    """Both guards on hook JSON in the scratch repo of GuardRepo."""

    def test_gh_api_writes_are_refused(self) -> None:
        self.assert_refused(["gh api repos/o/r/releases -f tag_name=v9.9.9", "gh api repos/o/r/releases --input body.json",
                             "gh api graphql -f query='mutation{createRef(input:{repositoryId:\"R\",name:\"refs/tags/v9\","
                             f"oid:\"{self.a}\"}}){{ref{{name}}}}}}'",
                             "gh api graphql -F query=@q.graphql", "gh api graphql --input q.json"], "a gh api write")

    def test_gh_api_reads_run(self) -> None:
        self.assert_allowed(["gh api repos/o/r/pulls/7/comments", "gh api 'repos/{owner}/{repo}/pulls?state=open' --paginate --jq '.[].number'",
                             "gh api -X GET search/issues -f q=repo:o/r", "gh api --method HEAD repos/o/r",
                             "gh api graphql -f query='query{viewer{login}}'",
                             "gh api graphql -f query='query($o:String!){repository(owner:$o,name:\"r\"){id}}' -F o=x",
                             "gh api repos/o/r/pulls > prs.json"])

    def test_gh_api_lines_the_guard_cannot_read_are_refused(self) -> None:
        commands = ["gh api $ARGS", "gh api repos/o/r/x $(echo -X POST)", "gh api {-X,POST} repos/o/r/x",
                    "gh api --unknown graphql repos/o/r -f a=b", "gh api graphql repos/o/r -f a=b"]
        self.assert_refused(commands)
        for command in commands:
            reason = self.guard("claude", command)[1]
            self.assertTrue(CANNOT in reason or "a gh api write" in reason, (command, reason))

    def test_release_create_target_off_the_local_tag(self) -> None:
        self.stub("ok")
        self.assert_refused([f"gh release create v1.0.0 --target {self.b}"], "release-check failed",
                            f"local tag v1.0.0 at {self.a}, --target at {self.b}")
        self.assert_refused(["gh release create v1.0.0 --target nowhere"], "release-check failed: target nowhere does not resolve")
        self.assertFalse(self.calls.exists())
        decision, reason, _ = self.guard("claude", f"gh release create v1.0.0 --target {self.a}")
        self.assertEqual(decision, "ask")
        self.assertIn(f"a release create at {self.a}", reason)
        self.assertIn("release-check: ok", reason)
        self.assertIn(f"--sha {self.a}", self.calls.read_text())

    def test_gh_release_reads_run(self) -> None:
        self.assert_allowed(["gh release list", "gh release view v1.0.0", "gh -R o/r release view v1.0.0",
                             "gh release download v1.0.0", "gh release verify v1.0.0",
                             "gh release verify-asset v1.0.0 x.tgz"])

    def test_family_writes_are_refused(self) -> None:
        for command, path in (("gh alias set rel 'release create'", "alias set"), ("gh alias delete rel", "alias delete"),
                              ("gh alias import a.yml", "alias import"), ("gh repo edit --default-branch x", "repo edit"),
                              ("gh repo delete o/r --yes", "repo delete"), ("gh repo sync", "repo sync"),
                              ("gh repo fork", "repo fork"), ("gh repo set-default o/r", "repo set-default"),
                              ("gh repo deploy-key add k.pub --allow-write", "repo deploy-key add"),
                              ("gh repo autolink create x y", "repo autolink create"), ("gh workflow run release.yml", "workflow run"),
                              ("gh workflow disable ci.yml", "workflow disable"), ("gh secret set X", "secret set"),
                              ("gh secret delete X", "secret delete"), ("gh variable set X", "variable set"),
                              ("gh variable delete X", "variable delete"), ("gh ruleset frob 1", "ruleset frob")):
            self.assert_refused([command], f"a gh {path}")

    def test_family_reads_run(self) -> None:
        self.assert_allowed(["gh alias list", "gh ruleset list", "gh ruleset view 1", "gh ruleset check main", "gh repo view",
                             "gh repo list", "gh repo clone o/r", "gh repo deploy-key list", "gh repo autolink list",
                             "gh repo gitignore view Python", "gh repo license list", "gh workflow list", "gh workflow view ci.yml",
                             "gh secret list", "gh variable list", "gh variable get X", "gh repo deploy-key", "gh workflow"])

    def test_admin_and_unreadable_merges_are_refused(self) -> None:
        self.assert_refused(["gh pr merge 12 --admin --rebase", "gh pr merge --admin=true 12", "gh pr -R o/r merge 12 --admin"],
                            "a merge that bypasses branch protection")
        self.assert_refused(["gh pr merge 12 --rebase --match-head-commit $SHA"], CANNOT)

    def test_everyday_merge_runs(self) -> None:
        self.assert_allowed([f"gh pr merge 12 --rebase --match-head-commit {self.a}", "gh pr merge --auto --rebase 12"])

    def test_unchanged_builtins_run(self) -> None:
        self.assert_allowed(['gh pr create --title x --body "$(cat notes.md)"', "gh pr view 7 --json state",
                             "gh issue view 89", "gh run list", "gh run watch 1", "gh auth status", "gh label list",
                             "gh help api", "gh --version", "gh extension list",
                             "gh pr view 7 --json state > pr.json", "gh pr view 7 2>&1"])

    def test_gh_as_text_runs(self) -> None:
        self.assert_allowed(["grep -rn gh skill", "rg gh api", "which gh git", "ls ~/.config/gh", "command -v gh >/dev/null",
                             "command -v gh > /dev/null 2>&1", "brew install gh", "mkdir /tmp/gh /tmp/x",
                             "echo gh api -X POST repos/o/r/releases"])

    def test_wrapped_gh_is_refused(self) -> None:
        delete = "gh release delete v1.0.0"
        self.assert_refused([f"timeout 30 {delete}", f"/opt/homebrew/bin/{delete}", f"GH_REPO=o/r {delete}",
                             f"sudo -u me {delete}", f"env -i {delete}", f"nice -n 5 {delete}", f"exec {delete}",
                             f"if {delete}; then :; fi", f"sudo --user me {delete}", f"timeout --signal KILL 30 {delete}",
                             f"env --unset X {delete}"], "a gh release delete")
        self.assert_refused(["sh -c 'gh api -X POST repos/o/r/releases -f tag_name=v9'",
                             "command gh api -X DELETE repos/o/r/git/refs/tags/v1.0.0",
                             "X=$(gh api -X POST repos/o/r/releases -f tag_name=v9)"], "a gh api write")

    def test_a_line_continuation_or_a_quoted_substitution_hides_no_gh_write(self) -> None:
        write = "gh api -X DELETE repos/o/r/git/refs/tags/v1"
        self.assert_refused(["gh api \\\n  -X DELETE repos/o/r/git/refs/tags/v1", f'X="$({write})"', f'echo "`{write}`"',
                             f'echo "${{x:-$({write})}}"', f'echo "$(echo "$({write})")"', f'echo "$(true # )\n{write})"',
                             f'echo "$(echo ${{x:-)}}; {write})"', f'bash -c "echo \\"\\$({write})\\""',
                             f'echo "$(cat <<X\nit\'s\nX\n{write})"', f"echo hi # \\\n{write}", f"env -S '{write}'",
                             "env -iS 'gh api' -X DELETE repos/o/r/git/refs/tags/v1", f"env '--split-string={write}'",
                             f'echo "$(case x in x) {write};; esac)"', f'echo "$(ca\\\nse x in x) {write};; esac)"',
                             f"sh -c 'echo hi # \\\n{write}'", f"echo `echo \\`{write}\\``"], "a gh api write")
        self.assert_allowed(["gh pr view 7 \\\n  --json state", "gh pr create --title \"${T}\" --body \"$(cat <<'EOF'\nRun gh api -X POST repos/x\nEOF\n)\"",
'X="$(gh pr view 7 --json state)"', f"echo '$({write})'",
                             f'echo "\\$({write})"', f'echo "\\`{write}\\`"', "git commit -m \"$(cat <<EOF\nit's $(date)\nEOF\n)\" && gh pr view 7",
                             f"env X=1 git log -S '{write}'"])

    def test_fed_gh_is_refused(self) -> None:
        self.assert_refused(["echo 'api -X POST repos/o/r/releases' | xargs gh", "echo v1.0.0 | xargs gh release view"], CANNOT)

    def test_a_line_that_fails_to_parse_asks_when_it_holds_gh(self) -> None:
        self.assert_refused(["gh pr merge 7 --admin --subject $'Fix the user\\'s bug'"], "a merge that bypasses branch protection")
        self.assert_refused(["gh pr merge 7 --admin --subject 'Fix the user's bug'",
                             "echo it's; gh api -X POST repos/o/r/releases"], CANNOT)
        self.assert_refused(["gh release delete v1.0.0 -y  # don't keep it", "# Don't wait\ngh release delete v1.0.0\n# It's gone"], "a gh release delete")
        self.assert_allowed(["echo don't", "grep -rn 'don't"])

    def test_gh_behind_what_the_guard_does_not_list_is_refused(self) -> None:
        delete = "gh release delete v1"
        self.assert_refused([f"2>/dev/null {delete}", f">/dev/null {delete}", f"2> /dev/null {delete}", f"sudo -p x {delete}",
                             f"sudo -iu root {delete}", f"exec -a foo {delete}", f"env -P /usr/bin {delete}", f"op run -- {delete}",
                             f"direnv exec . {delete}", f"stdbuf -oL {delete}", f"caffeinate -i {delete}", f"doas {delete}",
                             f"flock /tmp/l {delete}", f"time -o f {delete}", f"ssh box {delete}"], "a gh release delete")
        self.assert_refused(["g''h release delete v1", '"g"h release delete v1', "\\gh release delete v1"],
                            "a gh release delete", every_harness=True)
        self.assert_refused(["ssh box gh release create v9"], "a release create")

    def test_a_quoted_redirection_sign_is_an_argument(self) -> None:
        self.assert_refused(["gh pr merge 12 --rebase --subject '>' --admin", "gh pr merge 12 --subject \"<\" --admin",
                             "gh pr merge 12 --subject \\> --admin"], "a merge that bypasses branch protection")
        self.assert_refused(["gh api graphql -t '<' -fquery='mutation{createRef(input:{})}'"], "a gh api write")
        self.assert_allowed(["gh pr view 7 --json state --jq '.a > 1' > out.json", "gh pr view 7 2>/dev/null"])

    def test_a_glob_in_a_decision_word_is_refused(self) -> None:
        self.assert_refused(["gh pr mer? 12 --admin", "gh extension exe? my-ext", "gh rel* delete v1",
                             "gh api repos/o/r/pulls?state=open"], CANNOT)
        self.assert_refused(["gh release de[l]ete v1"], "a gh release command")
        self.assert_allowed(["gh api 'repos/o/r/pulls?state=open'", 'gh api repos/o/r/pulls --jq ".[].number"'])

    def test_a_release_on_another_repository_is_refused_unchecked(self) -> None:
        self.stub("ok")
        reason = "a gh release on another repository"
        self.assert_refused(["gh release create v1.0.0 -R other/repo", "gh release create v1.0.0 --repo=o/r", "gh -R o/r release create v1.0.0",
                             "GH_REPO=o/r gh release create v1.0.0", "gh release create v1.0.0 -Ro/r"], reason)
        self.assert_refused(["gh release create v1.0.0"], reason, env={**os.environ, "GH_REPO": "o/r"})
        self.assertFalse(self.calls.exists())

    def test_graphql_read_needs_the_graphql_endpoint(self) -> None:
        self.assert_refused(["gh api repos/o/r/graphql -f query='query{viewer{login}}'", "gh api foo/graphql -f a=b"], "a gh api write")
        self.assert_allowed(["gh api https://api.github.com/graphql -f query='query{viewer{login}}'"])

    def test_run_writes_are_refused(self) -> None:
        self.assert_refused(["gh run rerun 1", "gh run cancel 1", "gh run delete 1"], "a gh run")
        self.assert_allowed(["gh run list", "gh run view 1", "gh run watch 1", "gh run download 1", "gh run"])


class GhKitTextTests(unittest.TestCase):
    """The kit text names the gh rules, the residuals and the literal merge sha."""

    def test_kit_text_names_the_gh_rules(self) -> None:
        kit = (PACKAGE_ROOT / "reference" / "kit.md").read_text()
        for value in ("gh api", "gh pr merge --admin", "push.followTags", "rulesets", "#98", "gh auth token", "gh ssh-key add",
                      "gh agent-task create", "GitHub MCP tools"):
            self.assertIn(value, kit)
        rules = next(line for line in (PACKAGE_ROOT / "skill" / "references" / "codex.md").read_text().splitlines()
                     if "Command rules" in line)
        self.assertIn("gh api", rules)
        self.assertIn("gh release", rules)
        for path in (PACKAGE_ROOT / "skill" / "SKILL.md", PACKAGE_ROOT / "skills" / "release" / "SKILL.md"):
            sentence = next(part for part in re.split(r"(?<=\.) ", path.read_text()) if "--match-head-commit" in part)
            self.assertIn("literal hash", sentence, path)
        for harness in ("claude", "codex"):
            self.assertIn("gh", (PACKAGE_ROOT / harness / "hooks" / "git-guard.sh").read_text().splitlines()[1].split(), harness)
