#!/usr/bin/env python3
"""Held-out oracle tests for the Codex home credentials (spec: Codex Home Credentials).

One test per `## Acceptance flows` item (F<n>), one for the confined gate and one for the kit text; each
docstring names the `## Acceptance oracle` lines (O<n>) it checks. Seams: `bin/install.mjs init` and `upgrade` and
`check_setup.py --harness codex` as subprocesses on a scratch project, and the gate launcher as the installed Stop
hook starts it, on macOS with the native Codex. HOME is a scratch folder in each of them: no test reads the real
home folder. Every name and every "secret" in the scratch projects is invented.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
import unittest
import uuid
from pathlib import Path

from codex_kit_copy_support import outside_launcher, put, ROOT, Scratch, STOP, tree

CHECKER = ROOT / "skill" / "scripts" / "check_setup.py"
CODEX_REF = ROOT / "skill" / "references" / "codex.md"
KIT_REF = ROOT / "reference" / "kit.md"
CANARY = ROOT / "scripts" / "canary_codex.sh"

CONFIG = ".codex/config.toml"
D1 = ("~/.aws", "~/.azure", "~/.config/gcloud", "~/.kube", "~/.gnupg", "~/.netrc", "~/.docker/config.json", "~/.npmrc")
DOCKER_READ = {"~/.docker/config.json": "read"}
OPEN_PREFIXES = ("~/.ssh", "~/.config/gh")
ENV_DENY = dict.fromkeys((".env", ".env.*", "**/.env", "**/.env.*"), "deny")
FILESYSTEM = ("permissions", "dev-workspace", "filesystem")
DOCKER_FILESYSTEM = ("permissions", "dev-docker", "filesystem")
WORKSPACE_ROOTS = FILESYSTEM + (":workspace_roots",)
OPT_OUT = '"~/.npmrc" = "read"'
MINIMUM = (0, 173, 0)

HEADER = re.compile(r"^\s*\[(?!\[)")

# The gate command of the confined flow: arguments `<report> <exit code> [<label>=<path> ...]`. It tells a denial
# (EPERM, EACCES) from a missing file, which raises, and never prints what it read.
PROBE = r'''import errno, json, sys
from pathlib import Path
report, code, *targets = sys.argv[1:]
result = {}
for target in targets:
    label, path = target.split("=", 1)
    try:
        Path(path).read_text()
        result[label] = "read"
    except OSError as error:
        if error.errno not in (errno.EPERM, errno.EACCES):
            raise
        result[label] = "denied"
Path(report).write_text(json.dumps(result))
print("pelican gate ends with " + code)
raise SystemExit(int(code))
'''


def header_path(line: str) -> tuple[str, ...]:
    """The key path a `[a.b."c"]` table header line declares."""
    data = tomllib.loads(line.strip() + "\n")
    path: list[str] = []
    while isinstance(data, dict) and len(data) == 1:
        key, data = next(iter(data.items()))
        path.append(key)
    return tuple(path)


def tables(text: str) -> list[tuple[tuple[str, ...], str]]:
    """The text cut at each table header: (header path, () for the root keys; text of the table)."""
    blocks: list[tuple[tuple[str, ...], str]] = [((), "")]
    for line in text.splitlines(keepends=True):
        if HEADER.match(line):
            blocks.append((header_path(line), line))
        else:
            blocks[-1] = (blocks[-1][0], blocks[-1][1] + line)
    return blocks


def with_filesystem(text: str, keys: dict[str, str], drop: tuple[tuple[str, ...], ...] = ()) -> str:
    """`text` whose `[permissions.dev-workspace.filesystem]` table holds `keys` only (none: no table), without the
    tables of `drop`."""
    own = "".join(f'"{key}" = "{value}"\n' for key, value in keys.items())
    out = []
    for path, block in tables(text):
        if path == WORKSPACE_ROOTS and keys:
            out.append(f"[permissions.dev-workspace.filesystem]\n{own}\n")
        if path != FILESYSTEM and path not in drop:
            out.append(block)
    return "".join(out)


def earlier_config(text: str, keys: dict[str, str] | None = None) -> str:
    """The kit config as the earlier kit wrote it: no home path rule, but the project's own `keys`."""
    return with_filesystem(text, keys or {}, (DOCKER_FILESYSTEM,))


def rule_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if "filesystem rule" in line]


def matching(blocks: list[str], *patterns: str) -> list[str]:
    return [block for block in blocks if all(re.search(pattern, block, re.IGNORECASE) for pattern in patterns)]


class HomeCredentialsCase(unittest.TestCase):
    def config_text(self, project: Scratch) -> str:
        return (project.main / CONFIG).read_text()

    def config(self, project: Scratch) -> dict:
        return tomllib.loads(self.config_text(project))

    def write_config(self, project: Scratch, text: str) -> None:
        tomllib.loads(text)
        put(project.main / CONFIG, text)

    def setup_rules(self, project: Scratch) -> list[str]:
        """The `filesystem rule` lines of `check_setup.py --harness codex` on the project."""
        done = project.run(project.main, sys.executable, str(CHECKER), "--harness", "codex", "--home",
                           str(project.home), "--repo", str(project.main), expected=None)
        self.assertIn(done.returncode, (0, 1), done.stderr[-1500:])
        return rule_lines(done.stdout + done.stderr)

    def assert_kit_rules(self, config: dict) -> None:
        """O1 and O2 on a parsed `.codex/config.toml`."""
        permissions = config["permissions"]
        filesystem = permissions["dev-workspace"].get("filesystem", {})
        with self.subTest(oracle=1):
            self.assertEqual({path: filesystem.get(path) for path in D1}, dict.fromkeys(D1, "deny"))
            self.assertEqual([key for key in filesystem if key.startswith(OPEN_PREFIXES)], [])
            self.assertEqual(filesystem.get(":workspace_roots"), ENV_DENY)
        with self.subTest(oracle=2):
            self.assertEqual(permissions["dev-docker"].get("filesystem"), DOCKER_READ)


class NewProjectTests(HomeCredentialsCase):
    def test_f1_new_project_denies_the_home_credentials_and_passes_the_setup_check(self) -> None:
        """F1, O1, O2, O5: `init` writes the eight home path rules and the `dev-docker` exception;
        `check_setup.py` is quiet on them, names a missing rule and an exception below a blocked folder, and
        accepts a whole path the project opened."""
        project = Scratch(self)
        self.assert_kit_rules(self.config(project))
        kit = self.config_text(project)
        denied = dict.fromkeys(D1, "deny")
        others = {path: value for path, value in denied.items() if path != "~/.aws"}
        rows = (("kit config", None, []),
                ("no ~/.aws key", others, ["missing Codex filesystem rule: ~/.aws"]),
                ("own value", {**denied, "~/.aws": "read"}, []),
                ("exception below", {**denied, "~/.aws/config": "read"},
                 ["unsupported Codex filesystem rule below ~/.aws: ~/.aws/config"]))
        for form, keys, expected in rows:
            with self.subTest(oracle=5, form=form):
                self.write_config(project, kit if keys is None else with_filesystem(kit, keys))
                lines = self.setup_rules(project)
                self.assertEqual(len(lines), len(expected), lines)
                for line, text in zip(lines, expected):
                    self.assertRegex(line, re.escape(text) + r"(?![\w/])")


class UpgradeTests(HomeCredentialsCase):
    def test_f2_upgrade_adds_the_rules_and_keeps_the_own_values(self) -> None:
        """F2, O3, O4: `upgrade` of the earlier kit config adds the rules, a second one changes nothing; a project
        that opened `~/.npmrc` keeps it and its own `~/.foo`, gets the seven other rules, reads the kept key on
        stdout, and passes the setup check."""
        project = Scratch(self)
        kit = self.config_text(project)

        self.write_config(project, earlier_config(kit))
        project.install("upgrade")
        with self.subTest(oracle=3, upgrade="first"):
            self.assert_kit_rules(self.config(project))
        before = tree(project.main / ".codex")
        project.install("upgrade")
        with self.subTest(oracle=3, upgrade="second"):
            after = tree(project.main / ".codex")
            self.assertEqual([path for path in {**before, **after} if before.get(path, "") != after.get(path, "")], [])

        self.write_config(project, earlier_config(kit, {"~/.npmrc": "read", "~/.foo": "deny"}))
        stdout = project.install("upgrade").stdout
        with self.subTest(oracle=4):
            filesystem = self.config(project)["permissions"]["dev-workspace"]["filesystem"]
            home = {path: value for path, value in filesystem.items() if path.startswith("~/")}
            self.assertEqual(home, {**dict.fromkeys(D1, "deny"), "~/.npmrc": "read", "~/.foo": "deny"})
            self.assertEqual(filesystem.get(":workspace_roots"), ENV_DENY)
            self.assertIn(f"kept your own [permissions.dev-workspace.filesystem] ~/.npmrc in {CONFIG}", stdout)
        with self.subTest(oracle=5, form="after the upgrade"):
            self.assertEqual(self.setup_rules(project), [])


@outside_launcher
@unittest.skipUnless(sys.platform == "darwin", "the confined gate flow runs on macOS")
class ConfinedGateTests(HomeCredentialsCase):
    def native_project(self) -> Scratch:
        native = shutil.which("codex", path=os.environ.get("PATH", ""))
        if not native:
            self.skipTest("native Codex launcher unavailable on this host")
        version = subprocess.run([native, "--version"], capture_output=True, text=True, timeout=30)
        found = re.search(r"(\d+)\.(\d+)\.(\d+)", version.stdout)
        if not found or tuple(map(int, found.groups())) < MINIMUM:
            self.skipTest("the confined gate needs codex-cli 0.173.0 or later")
        project = Scratch(self)
        (project.bin / "codex").unlink()
        (project.bin / "codex").symlink_to(native)
        return project

    def gate(self, project: Scratch, code: int, **targets: Path) -> tuple[subprocess.CompletedProcess[str], dict]:
        """Run a gate command that reads each target and exits with `code`, through the installed Stop hook."""
        report = project.feature / f"report-{uuid.uuid4().hex}.json"
        put(project.feature / "home_probe.py", PROBE)
        config = json.loads((project.main / "dev-loop.json").read_text())
        config["commands"] = {"gate": shlex.join(["python3", "home_probe.py", report.name, str(code),
                                                  *(f"{label}={path}" for label, path in targets.items())])}
        put(project.feature / "dev-loop.json", json.dumps(config) + "\n")
        done = project.call("Stop", "gate.sh", **STOP)
        self.assertTrue(report.is_file(), f"the gate command did not end: {done.stdout[-1500:]} {done.stderr[-1500:]}")
        return done, json.loads(report.read_text())

    def test_gate_command_cannot_read_the_home_credentials(self) -> None:
        """O6, O7, O8: the gate a Stop hook starts reads a plain home file, not `.aws/` or `.netrc`, and not an
        `.aws` symlink or its target; with none of the blocked paths in HOME it runs and its result comes back."""
        project = self.native_project()
        home = project.home
        aws, netrc, plain, store = home / ".aws", home / ".netrc", home / "plain", home / "cloud-store"
        put(aws / "credentials", "invented-" + uuid.uuid4().hex)
        put(netrc, "invented-" + uuid.uuid4().hex)
        put(plain, "pelican\n")

        with self.subTest(oracle=6):
            done, result = self.gate(project, 0, aws=aws / "credentials", netrc=netrc, plain=plain)
            self.assertEqual(result, {"aws": "denied", "netrc": "denied", "plain": "read"})
            self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr[-1500:])

        aws.rename(store)
        aws.symlink_to(store)
        with self.subTest(oracle=7):
            done, result = self.gate(project, 0, link=aws / "credentials", target=store / "credentials", plain=plain)
            self.assertEqual(result, {"link": "denied", "target": "denied", "plain": "read"})
            self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr[-1500:])

        aws.unlink()
        shutil.rmtree(store)
        netrc.unlink()
        with self.subTest(oracle=8, exit=0):
            self.assertEqual([path for path in D1 if (home / path[2:]).exists()], [])
            done, result = self.gate(project, 0, plain=plain)
            self.assertEqual(result, {"plain": "read"})
            self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr[-1500:])
        with self.subTest(oracle=8, exit=7):
            done, _ = self.gate(project, 7, plain=plain)
            block = json.loads(done.stdout)
            self.assertEqual(block.get("decision"), "block")
            self.assertIn("pelican gate ends with 7", block.get("reason", ""))


class KitTextTests(unittest.TestCase):
    """The messages name what is missing and never print the text of the file."""

    def assert_names(self, text: str, names: tuple[str, ...]) -> None:
        self.assertEqual([name for name in names if name not in text], [], "not named")

    def test_kit_text_names_the_rules_the_opt_out_and_the_gaps(self) -> None:
        """O9, O10: the Codex route names the blocked paths, the opt-out and what stays readable; the kit
        reference has the upgrade note; the canary has a probe on a scratch HOME."""
        with self.subTest(oracle=9, file="codex.md"):
            text = CODEX_REF.read_text()
            self.assert_names(text, (*D1, OPT_OUT))
            sections = [part for part in re.split(r"(?m)(?=^#{1,6} )", text) if "~/.ssh" in part]
            self.assertTrue(sections, "no section names ~/.ssh")
            gaps = "\n".join(sections)
            for gap, pattern in (("gh login", r"`?gh`? login"), ("Codex login", r"\bCodex\b"),
                                 ("Claude login", r"\bClaude\b"), ("link target", r"\b(sym)?links?\b"),
                                 ("other home files", r"other[^.\n]*\bhome\b|\bhome\b[^.\n]*\bother|rest of the home")):
                self.assertTrue(re.search(pattern, gaps), f"gap not named: {gap}")
        with self.subTest(oracle=9, file="kit.md"):
            upgrade = KIT_REF.read_text().split("\n## Upgrade\n", 1)[1]
            notes = matching(re.split(r"\n\s*\n", upgrade), re.escape("~/.npmrc"))
            self.assertTrue(notes, "no upgrade note names ~/.npmrc")
            for what, pattern in (("opt-out", re.escape(OPT_OUT)), ("private npm registry", r"private[^.]*registr"),
                                  ("Yarn classic", r"yarn (classic|1)")):
                self.assertTrue(matching(["\n".join(notes)], pattern), f"upgrade note without: {what}")
        with self.subTest(oracle=10):
            text = CANARY.read_text()
            self.assertTrue([path for path in D1 if path[2:] in text], "no probe names a blocked home path")
            self.assertTrue(re.search(r"\bHOME=", text), "no probe sets a scratch HOME")


if __name__ == "__main__":
    unittest.main()
