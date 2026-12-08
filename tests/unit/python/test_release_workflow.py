"""The workflows as text: CI jobs and shards, the release workflow, its config and scripts."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from support import ROOT  # noqa: E402


class ReleaseWorkflowTests(unittest.TestCase):
    """Oracle 31 to 34: the workflows as text, the release config and scripts."""
    RC = "contains(github.ref_name, '-rc.')"

    def workflow(self, name: str) -> str:
        return (ROOT / ".github" / "workflows" / name).read_text()

    def step(self, text: str, name: str) -> str:
        start = text.index(f"      - name: {name}\n")
        end = text.find("\n      - ", start + 1)
        return text[start:end if end != -1 else len(text)]

    def test_checkout_fetches_all_tags(self) -> None:
        checkout = self.workflow("release.yml").split("actions/checkout@", 1)[1].split("\n\n", 1)[0]
        self.assertIn("fetch-depth: 0", checkout)
        self.assertIn("fetch-tags: true", checkout)

    def test_promoted_step_runs_for_a_final_tag_before_the_changelog(self) -> None:
        text = self.workflow("release.yml")
        step = self.step(text, "Check the kit source of the release candidate")
        self.assertIn(f"if: ${{{{ !{self.RC} }}}}\n", step)
        self.assertIn('run: python3 scripts/repo_rules.py promoted --tag "$GITHUB_REF_NAME"', step)
        self.assertLess(text.index(step), text.index("release-notes --tag"))

    def test_release_step_marks_a_candidate_as_pre_release(self) -> None:
        step = self.step(self.workflow("release.yml"), "Create or update release")
        self.assertIn(f"prerelease: ${{{{ {self.RC} }}}}\n", step)
        self.assertIn(f"makeLatest: ${{{{ !{self.RC} }}}}\n", step)

    def test_release_notes_step(self) -> None:
        text = self.workflow("release.yml")
        self.assertNotIn("git-cliff-action", text)
        step = self.step(text, "Write the release notes")
        self.assertIn('run: python3 .agents/skills/dev-loop/scripts/devloop.py release-notes --tag "$GITHUB_REF_NAME" --output CHANGES.md', step)
        self.assertLess(text.index("Check the kit source of the release candidate"), text.index(step))
        self.assertLess(text.index(step), text.index("bodyFile: CHANGES.md"))

    def test_changes_job(self) -> None:
        ci = self.workflow("ci.yml")
        changes = ci.split("  changes:\n", 1)[1].split("\n  test-shards:\n", 1)[0]
        for needle in ("fetch-depth: 0", "path: .devloop-base", "skip=false",
                       ".devloop-base/.agents/skills/dev-loop/scripts/devloop.py ci-skip", "--github-output",
                       '--base "${{ github.event.pull_request.base.sha || github.event.before }}"',
                       "ref: ${{ github.event.pull_request.base.sha || github.event.before }}\n          path: .devloop-base",
                       "- uses: actions/setup-python@", 'python-version: "3.14"'):
            with self.subTest(needle=needle):
                self.assertIn(needle, changes)
        jobs = self.jobs(ci)
        self.assertEqual(list(jobs), ["changes", "test-shards", "hygiene", "test", "acceptance"])
        for name in ("test-shards", "acceptance"):
            with self.subTest(job=name):
                self.assertIn("    needs: changes\n", jobs[name])
                self.assertIn("    if: ${{ !cancelled() && needs.changes.outputs.skip != 'true' }}\n", jobs[name])
        self.assertIn("      fail-fast: false\n", jobs["test-shards"])

    @staticmethod
    def jobs(ci: str) -> dict[str, str]:
        parts = re.split(r"^  ([\w-]+):\n", ci.split("\njobs:\n", 1)[1], flags=re.M)
        return dict(zip(parts[1::2], parts[2::2]))

    def test_the_test_job_passes_only_on_a_skip_with_hygiene_or_every_shard_green(self) -> None:
        job = self.jobs(self.workflow("ci.yml"))["test"]
        self.assertIn("    needs: [changes, test-shards, hygiene]\n    if: ${{ always() }}\n", job)
        self.assertIn("SHARDS: ${{ needs.test-shards.result }}\n", job)
        self.assertIn("SKIP: ${{ needs.changes.outputs.skip }}\n", job)
        self.assertIn("HYGIENE: ${{ needs.hygiene.result }}\n", job)
        run = job.split("        run: ", 1)[1].strip().strip("'")
        for skip, hygiene, shards, code in (("true", "success", "skipped", 0), ("false", "skipped", "success", 0),
                                            ("true", "failure", "skipped", 1), ("true", "skipped", "skipped", 1),
                                            ("false", "skipped", "failure", 1), ("", "skipped", "skipped", 1),
                                            ("false", "skipped", "cancelled", 1)):
            with self.subTest(skip=skip, hygiene=hygiene, shards=shards):
                result = subprocess.run(["bash", "-c", run], env={"SKIP": skip, "HYGIENE": hygiene, "SHARDS": shards})
                self.assertEqual(result.returncode == 0, code == 0)

    def test_hygiene_job(self) -> None:
        job = self.jobs(self.workflow("ci.yml"))["hygiene"]
        for needle in ("    needs: changes\n", "    if: ${{ !cancelled() && needs.changes.outputs.skip == 'true' }}\n",
                       "run: node --test tests/unit/node/payload.test.mjs\n",
                       "DEVLOOP_TEST_MODULES: test_repo_rules,test_stacks_setup\n",
                       "run: python3 tests/unit/python/test_dev_loop.py\n"):
            with self.subTest(needle=needle):
                self.assertIn(needle, job)
        for needle in ("npm ci", "playwright", "git-cliff"):
            with self.subTest(absent=needle):
                self.assertNotIn(needle, job)

    def test_the_shard_jobs_pass_their_part_to_the_runner(self) -> None:
        jobs = self.jobs(self.workflow("ci.yml"))
        self.assertIn("        part: [installer, 1/4, 2/4, 3/4, 4/4]\n", jobs["test-shards"])
        self.assertIn("DEVLOOP_TEST_SHARD: ${{ matrix.part }}\n", self.step(jobs["test-shards"], "Skill suite"))
        self.assertNotIn("DEVLOOP_TEST_SHARD", jobs["acceptance"])
        self.assertIn('      DEVLOOP_TEST_JOBS: "8"\n', jobs["acceptance"])
        self.assertNotIn("DEVLOOP_TEST_JOBS", jobs["test-shards"])
        self.assertIn("if: ${{ matrix.part == 'installer' }}\n", self.step(jobs["test-shards"], "Installer suite"))

    def test_a_retarget_runs_ci_again_on_the_new_base(self) -> None:
        ci = self.workflow("ci.yml")
        self.assertIn("  pull_request:\n    types: [opened, synchronize, reopened, edited]\n", ci)
        cancel = "cancel-in-progress: ${{ github.event_name == 'pull_request' && github.event.action != 'edited' }}\n"
        self.assertIn(cancel, ci)
        self.assertNotIn("github.event.action", ci.replace(cancel, "").replace(self.BODY_EDIT, ""))
        for path in ("reference/kit.md", "skills/release/SKILL.md"):
            with self.subTest(path=path):
                self.assertIn("List `edited` in the `pull_request` types", (ROOT / path).read_text())

    BODY_EDIT = "${{ github.event.action == 'edited' && !github.event.changes.base }}"

    def run_skip_step(self, text: str, target: str, ci_skip: str, body_edit: str = "false",
                      last_run: tuple[str, int] = ("", 1)) -> tuple[str, list[str]]:
        step = text.split("      - id: skip\n", 1)[1].split("\n```", 1)[0].split("\n\n", 1)[0]
        env_block, run = step.split("        run: |\n", 1)
        env_block = "\n" + env_block.split("        env:\n", 1)[1]
        with tempfile.TemporaryDirectory() as tmp:
            scripts = Path(tmp, ".devloop-base/.agents/skills/dev-loop/scripts")
            scripts.mkdir(parents=True)
            (scripts / "ci_skip.py").write_text("")
            (scripts / "devloop.py").write_text(
                f"import os\nopen(os.environ['GITHUB_OUTPUT'], 'a').write('skip={ci_skip}\\n')\n")
            gh = Path(tmp, "bin", "gh")
            gh.parent.mkdir()
            gh.write_text(f"#!{sys.executable}\nimport sys\nopen({str(Path(tmp, 'calls'))!r}, 'a')"
                          f".write(' '.join(sys.argv[1:]) + '\\n')\nprint({last_run[0]!r})\nsys.exit({last_run[1]})\n")
            gh.chmod(0o755)
            env = {**os.environ, "GITHUB_OUTPUT": str(Path(tmp, "out")), "GITHUB_REPOSITORY": "o/r",
                   "PATH": f"{gh.parent}{os.pathsep}{os.environ['PATH']}"}
            values = {"${{ github.base_ref || github.ref_name }}": target,
                      "${{ github.event.repository.default_branch }}": "trunk", self.BODY_EDIT: body_edit,
                      "${{ github.event.pull_request.head.sha }}": "HEAD", "${{ github.token }}": "token"}
            for line in env_block.splitlines()[1:]:
                key, value = line.strip().split(": ", 1)
                env[key] = values[value]
            script = textwrap.dedent(run).replace(
                "${{ github.event.pull_request.base.sha || github.event.before }}", "BASE")
            subprocess.run(["bash", "-euc", script], cwd=tmp, env=env, check=True)
            calls = Path(tmp, "calls").read_text().splitlines() if Path(tmp, "calls").exists() else []
            return Path(tmp, "out").read_text(), calls

    def test_changes_job_skips_only_on_a_default_branch_base(self) -> None:
        sources = {"ci.yml": self.workflow("ci.yml"), "reference/kit.md": (ROOT / "reference/kit.md").read_text(),
                   "skills/release/SKILL.md": (ROOT / "skills/release/SKILL.md").read_text()}
        for source, text in sources.items():
            for event, target, skip in (("pull_request", "trunk", "true"), ("push", "trunk", "true"),
                                        ("push", "feature", "false"), ("pull_request", "other", "false")):
                with self.subTest(source=source, event=event, target=target):
                    self.assertEqual(self.run_skip_step(text, target, "true")[0], f"skip={skip}\n")

    def test_a_body_edit_skips_only_after_a_green_run_on_the_head(self) -> None:
        ci = self.workflow("ci.yml")
        query = ("run list --repo o/r --workflow ci.yml --event pull_request --commit HEAD --status completed "
                 "--limit 1 --json conclusion --jq .[0].conclusion // \"\"")
        for name, target, body_edit, last_run, skip, calls in (
                ("body edit after a green run", "trunk", "true", ("success", 0), "true", [query]),
                ("body edit after a red run", "trunk", "true", ("failure", 0), "false", [query]),
                ("body edit after a cancelled run", "trunk", "true", ("cancelled", 0), "false", [query]),
                ("body edit, gh fails", "trunk", "true", ("", 1), "false", [query]),
                ("body edit, no completed run", "trunk", "true", ("", 0), "false", [query]),
                ("retarget or other event", "trunk", "false", ("success", 0), "false", []),
                ("body edit on another base", "other", "true", ("success", 0), "false", [])):
            with self.subTest(name):
                self.assertEqual(self.run_skip_step(ci, target, "false", body_edit, last_run),
                                 (f"skip={skip}\n", calls))
        changes = self.jobs(ci)["changes"]
        self.assertIn(f"          BODY_EDIT: {self.BODY_EDIT}\n", changes)
        self.assertIn("    permissions:\n      contents: read\n      actions: read\n", changes)

    def test_dev_loop_json(self) -> None:
        config = json.loads((ROOT / "dev-loop.json").read_text())
        self.assertEqual(config["release_notes"], "written")
        self.assertEqual(config["version_files"], ["package.json", "package-lock.json"])
        for key, value in (("release_prepare", "node bin/install.mjs upgrade"),
                           ("release_check", "scripts/release-check.sh"),
                           ("release_verify", "scripts/release-verify.sh")):
            with self.subTest(key=key):
                self.assertEqual(config["commands"][key], value)

    def test_release_check_script(self) -> None:
        text = (ROOT / "scripts" / "release-check.sh").read_text()
        self.assertIn("set -euo pipefail", text)
        self.assertIn("scripts/canary.sh", text)
        final = text.split("-rc.", 1)[1]
        self.assertIn('scripts/repo_rules.py promoted --tag "$RELEASE_TAG" --sha HEAD', final)

    def test_release_verify_cleans_up(self) -> None:
        script = ROOT / "scripts" / "release-verify.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, stubs = root / "repo", root / "bin"
            repo.mkdir()
            stubs.mkdir()
            for args in (("init", "-q", "-b", "main"), ("config", "user.email", "a@b"), ("config", "user.name", "a"),
                         ("commit", "-q", "--allow-empty", "-m", "a")):
                subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
            for code, ok, extra in ((0, True, ""), (1, False, ""), (0, False, "touch stray.txt\n")):
                with self.subTest(npx_exit=code, untracked=bool(extra)):
                    (stubs / "npx").write_text(f"#!/bin/sh\n{extra}exit {code}\n")
                    (stubs / "npx").chmod(0o755)
                    scratch = root / f"tmp{code}{len(extra)}"
                    scratch.mkdir()
                    env = {**os.environ, "RELEASE_TAG": "v9.9.9", "RELEASE_VERSION": "9.9.9", "TMPDIR": str(scratch),
                           "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}"}
                    result = subprocess.run([str(script)], cwd=repo, env=env, capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
                    self.assertEqual(list(scratch.iterdir()), [])

    def test_release_verify_never_waits_on_a_prompt(self) -> None:
        script = ROOT / "scripts" / "release-verify.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo, stubs, seen = root / "repo", root / "bin", root / "seen.txt"
            repo.mkdir()
            stubs.mkdir()
            for args in (("init", "-q", "-b", "main"), ("config", "user.email", "a@b"), ("config", "user.name", "a"),
                         ("commit", "-q", "--allow-empty", "-m", "a")):
                subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
            (stubs / "npx").write_text(
                "#!/bin/sh\n"
                '{ echo "prompt=$GIT_TERMINAL_PROMPT"\n'
                '  echo "url=$(git config --get url.git@github.com:.insteadof)"\n'
                '  echo "helper=$(git config --get credential.helper)"\n'
                f'  echo "fsmonitor=$(git config --get core.fsmonitor)"; }} > "{seen}"\n')
            (stubs / "npx").chmod(0o755)
            env = {**os.environ, "RELEASE_TAG": "v9.9.9", "TMPDIR": tmp, "GIT_CONFIG_COUNT": "2",
                   "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false",
                   "GIT_CONFIG_KEY_1": "credential.helper", "GIT_CONFIG_VALUE_1": "osxkeychain",
                   "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
                   "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}"}
            result = subprocess.run([str(script)], cwd=repo, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(seen.read_text().splitlines(), [
                "prompt=0", "url=", "helper=", "fsmonitor=false"])

    def test_test_and_acceptance_jobs_install_git_cliff_before_the_suite(self) -> None:
        ci = self.workflow("ci.yml")
        jobs = self.jobs(ci)
        test_job, acceptance_job = jobs["test-shards"], jobs["acceptance"]
        for job, suite in ((test_job, "run: npm test"), (acceptance_job, "run: scripts/acceptance.sh")):
            self.assertIn("git-cliff-2.14.2-x86_64-unknown-linux-gnu.tar.gz", job)
            self.assertIn("24f397c733add5390fdceee3a2088588ab0d5f944ce00d34cb7029b888cf2db4  git-cliff.tar.gz", job)
            self.assertIn('echo "$HOME/.local/bin" >> "$GITHUB_PATH"', job)
            self.assertLess(job.index("git-cliff-2.14.2"), job.index(suite))


class ImpactMapWorkflowTests(unittest.TestCase):
    def files(self) -> tuple[str, str]:
        folder = ROOT / ".github" / "workflows"
        return (folder / "impact-map.yml").read_text(), (folder / "ci.yml").read_text()

    def test_triggers_permissions_and_limits(self) -> None:
        text, _ = self.files()
        for needle in ('cron: "0 5 * * 1"', "workflow_dispatch:", "group: impact-map"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertIn("\npermissions:\n  contents: read\n\n", text)
        jobs = ReleaseWorkflowTests.jobs(text)
        self.assertEqual(sorted(jobs), ["publish", "trace"])
        self.assertNotIn("permissions:", jobs["trace"])
        for needle in ("timeout-minutes: 120", 'DEVLOOP_REQUIRE_DOCKER: "1"', "persist-credentials: false"):
            with self.subTest(needle=needle):
                self.assertIn(needle, jobs["trace"])
        self.assertIn("    needs: trace\n    permissions:\n      actions: write\n      contents: write\n"
                      "      pull-requests: write\n", jobs["publish"])
        self.assertNotIn("issues: write", text)

    def test_installs_what_the_shards_install(self) -> None:
        text, ci = self.files()
        trace = ReleaseWorkflowTests.jobs(text)["trace"]
        shards = ReleaseWorkflowTests.jobs(ci)["test-shards"]
        for action in ("actions/checkout", "actions/setup-node", "actions/setup-python"):
            with self.subTest(action=action):
                uses = re.compile(rf"uses: {action}@\S+ # \S+")
                self.assertEqual(uses.findall(trace), uses.findall(shards))
        self.assertIn("node-version: 24", trace)
        self.assertIn('python-version: "3.14"', trace)
        for name in ("Install Playwright and Chromium", "Install git-cliff"):
            with self.subTest(step=name):
                self.assertEqual(ReleaseWorkflowTests.step(self, trace, name).strip(),
                                 ReleaseWorkflowTests.step(self, shards, name).strip())
        self.assertIn("sudo apt-get install -y strace", trace)

    def test_both_jobs_check_out_main(self) -> None:
        text, _ = self.files()
        for name, job in ReleaseWorkflowTests.jobs(text).items():
            with self.subTest(job=name):
                self.assertRegex(job, r"actions/checkout@\S+ # \S+\n\s+with:\n\s+ref: main\n")

    def test_the_map_goes_from_trace_to_publish_as_an_artifact(self) -> None:
        text, _ = self.files()
        jobs = ReleaseWorkflowTests.jobs(text)
        self.assertRegex(jobs["trace"], r"uses: actions/upload-artifact@\S+ # \S+\n\s+with:\n\s+name: impact-map\n"
                                        r"\s+path: tests/impact-map.json\n")
        self.assertRegex(jobs["publish"], r"uses: actions/download-artifact@\S+ # \S+\n\s+with:\n"
                                          r"\s+name: impact-map\n\s+path: tests\n")
        self.assertLess(jobs["trace"].index("Trace the suites"), jobs["trace"].index("upload-artifact"))

    def test_the_refresh_starts_ci_then_opens_a_pr(self) -> None:
        text, ci = self.files()
        push = ReleaseWorkflowTests.step(self, text, "Push the new map")
        steps = ("gh pr list --app github-actions --head chore/impact-map --state open",
                 "git push --force origin chore/impact-map", "gh workflow run ci.yml --ref chore/impact-map",
                 "gh pr create --base main --head chore/impact-map")
        for needle in steps:
            with self.subTest(needle=needle):
                self.assertIn(needle, push)
        self.assertEqual([push.index(s) for s in steps], sorted(push.index(s) for s in steps))
        self.assertIn('--body "Closes #327', push)
        self.assertNotIn("gh issue", text)
        self.assertRegex(ci, r"\non:\n(  \S.*\n(    .*\n)*)*  workflow_dispatch:\n")

    def test_an_unchanged_map_closes_the_open_refresh_pr(self) -> None:
        text, _ = self.files()
        push = ReleaseWorkflowTests.step(self, text, "Push the new map")
        unchanged = push.split("git status --porcelain -- tests/impact-map.json", 1)[1].split("exit 0", 1)[0]
        self.assertIn('gh pr close "$pr"', unchanged)
        self.assertIn("--delete-branch", unchanged)

    def test_a_dispatched_ci_run_never_calls_ci_skip(self) -> None:
        _, ci = self.files()
        self.assertIn("      - id: skip\n        if: github.event_name != 'workflow_dispatch'\n", ci)

    def test_trace_and_push_steps(self) -> None:
        text, _ = self.files()
        jobs = ReleaseWorkflowTests.jobs(text)
        trace = ReleaseWorkflowTests.step(self, jobs["trace"], "Trace the suites")
        self.assertIn("python3 scripts/impact_map.py trace --jobs 4", trace)
        push = ReleaseWorkflowTests.step(self, jobs["publish"], "Push the new map")
        for needle in ("git status --porcelain -- tests/impact-map.json", "git switch -c chore/impact-map",
                       "🔧(tests) #327: Refresh the impact map", "git push --force origin chore/impact-map",
                       "GH_TOKEN: ${{ github.token }}"):
            with self.subTest(needle=needle):
                self.assertIn(needle, push)
