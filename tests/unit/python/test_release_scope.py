#!/usr/bin/env python3
"""Tests for `release_scope.py`: unit audit scope, exclusions, coverage."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import support  # noqa: E402, F401

import release  # noqa: E402
import release_scope  # noqa: E402
from release_unit_fixtures import KIT_FILE, MANIFEST, UnitCase, manifest, sha256  # noqa: E402


class ReleaseScopeTests(UnitCase):
    def planned(self) -> tuple[list[str], list[str]]:
        return release_scope.planned(self.repo, self.entries(), self.kit())

    def kit(self) -> set[str]:
        return release_scope.kit_copies(self.repo, "HEAD", self.entries())[0]

    def coverage(self, skipped: dict | None = None, in_units: set[str] = frozenset(), absent: tuple = (),
                 reviewed: dict | None = None, overflow: bool = False) -> tuple[list[str], list[str]]:
        entries = self.entries()
        seen = {p: e[1] for p, e in entries.items() if p not in absent}
        return release_scope.coverage(self.repo, "HEAD", entries, self.kit(), seen | (reviewed or {}), skipped or {},
                                      set(in_units), overflow)

    def test_scope_and_exclude_of_a_plain_repo(self) -> None:
        scope, exclude = self.planned()
        self.assertEqual((scope, exclude), ([".dev-loop", "README.md", "src"], [".agents", "tests"]))
        self.assertEqual(release_scope.upstream_scope(scope, exclude), {".dev-loop", "README.md", "src", "!.agents", "!tests"})

    def test_kit_copy_rows(self) -> None:
        self.commit({KIT_FILE: "edited\n"})
        scope, exclude = self.planned()
        self.assertIn(".agents", scope)
        self.assertEqual(exclude, ["tests"])

        self.commit({KIT_FILE: "kit\n", ".agents/skills/mine/SKILL.md": "mine\n"})
        scope, exclude = self.planned()
        self.assertIn(".agents", scope)
        self.assertEqual(exclude, [".agents/skills/dev-loop", "tests"])

        link = ".claude/skills/dev-loop"
        (self.repo / ".claude/skills").mkdir(parents=True)
        (self.repo / link).symlink_to("../x")
        for target, excluded in (("../x", True), ("../y", False)):
            with self.subTest(target=target):
                self.git("add", "-f", link)
                self.commit({MANIFEST: manifest({KIT_FILE: sha256("kit\n"), link: f"link:{target}"})})
                self.assertEqual(".claude" in self.planned()[1], excluded)

        (self.repo / KIT_FILE).chmod(0o755)
        self.commit({KIT_FILE: "kit\n", ".agents/skills/mine/SKILL.md": None, MANIFEST: manifest({KIT_FILE: sha256("kit\n")})})
        self.assertEqual(self.entries()[KIT_FILE][0], "100755")
        self.assertIn(".agents", self.planned()[1])

    def test_large_code_file_is_named(self) -> None:
        self.commit({"src/big.json": "x" * 40000, "docs/big.md": "x" * 40000, ".claude/big.test.md": "x" * 40000,
                     "skills/test/README.md": "a"})
        scope, exclude = self.planned()
        self.assertEqual([s for s in scope if "big" in s], [".claude/big.test.md", "src/big.json"])
        self.assertIn("skills", scope)
        self.assertEqual([e for e in exclude if e.startswith("skills")], [])

    def test_test_folder_under_github_is_in_scope(self) -> None:
        self.commit({".github/tests/a.yml": "a: 1\n"})
        scope, exclude = self.planned()
        self.assertIn(".github", scope)
        self.assertEqual([e for e in exclude if e.startswith(".github")], [])

    def test_coverage_rows(self) -> None:
        base = self.git("rev-parse", "HEAD")
        harness = (".claude/skills/test/SKILL.md", "skills/test/SKILL.md", ".claude/agents/x.test.md",
                   ".codex/tests/run.sh", ".agents/tests/run.sh", ".dev-loop/test/run.sh")
        rows = (
            ("missing", {}, {}, ["src/app.py"], [], {"absent": ("src/app.py",)}),
            ("other blob", {}, {}, ["src/app.py"], [], {"reviewed": {"src/app.py": "0" * 40}}),
            ("generated", {}, {"generated": ["src/app.py"]}, ["src/app.py"], [], {"absent": ("src/app.py",)}),
            ("large data file", {"src/SKILL.md": "a"}, {"large data file": ["src/SKILL.md"]}, ["src/SKILL.md"], [], {}),
            ("lockfile", {"package-lock.json": "{}"}, {"lockfile": ["package-lock.json"]}, [], ["package-lock.json"], {}),
            ("doc", {"notes.md": "a"}, {"doc": ["notes.md"]}, [], ["notes.md"], {}),
            ("empty", {"src/__init__.py": ""}, {}, [], ["src/__init__.py"], {}),
            ("binary", {"a.bin": b"a\0"}, {}, [], ["a.bin"], {}),
            ("readme", {}, {}, [], [], {"absent": ("README.md",)}),
            ("doc file in a unit", {"src/SKILL.md": "a"}, {}, ["src/SKILL.md"], [], {"in_units": {"src/SKILL.md"}, "overflow": True}),
            ("doc file listed as generated", {"notes.md": "a"}, {"generated": ["notes.md"]}, ["notes.md"], [],
             {"overflow": True}),
            ("edited kit copy", {KIT_FILE: "edited"}, {}, [KIT_FILE], [], {}),
            ("loaded by a harness, beside a plain test folder", dict.fromkeys([*harness, "src/test/run.sh"], "a"), {},
             sorted(harness), [], {}),
            ("skill named test, folder in another case", {"Skills/test/SKILL.md": "a"}, {}, ["Skills/test/SKILL.md"], [], {}),
            ("harness folder in another case", {".Claude/agents/y.test.md": "a"}, {}, [".Claude/agents/y.test.md"], [], {}),
            ("not code, upper-case doc ending", {"gen.py": "a", "NOTES.MD": "a"}, {"not code": ["gen.py"]}, [],
             ["NOTES.MD", "gen.py"], {"overflow": True}),
            ("symlinks, one with a reviewed blob", {}, {}, [], ["src/link", "src/seen"],
             {"links": ("src/link", "src/seen"), "absent": ("src/link",)}),
        )
        for name, files, skipped, unreviewed, not_reviewed, extra in rows:
            with self.subTest(name):
                self.git("reset", "-q", "--hard", base)
                for link in extra.pop("links", ()):
                    (self.repo / link).symlink_to("app.py")
                    self.git("add", link)
                self.commit(files)
                if files and "absent" not in extra:
                    extra = {"absent": tuple(files), **extra}
                self.assertEqual(self.coverage(skipped, **extra), (unreviewed, not_reviewed))

    def test_skipped_rows(self) -> None:
        script = "#!/bin/sh\n"
        refused = {"docs/install.sh": "a", "src/NOTICE.js": "a", "src/LICENSE-run.sh": "a", "documentation/lib.py": "a",
                   "src/install.md": script, "bin/run.command": script, "bin/x.ksh": script, "guide/hook.md": script,
                   "guide/tool.txt": "a", ".agents/skills/dev-loop/references/building.md": "a",
                   ".agents/skills/proj/steps.md": "a", ".codex/notes.md": "a", ".Claude/notes.md": "a"}
        allowed = {"LICENSE": "a", "LICENSE-MIT": "a", "src/Licence_apache": "a", "notes.md": "a"}
        not_code = {"config.xyz": "a"}
        executable = ("docs/install.sh", "src/install.md", "bin/run.command", "guide/tool.txt")
        files = {**refused, **allowed, **not_code}
        for name in executable:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).touch(mode=0o755)
        self.commit(files)
        self.assertEqual({p for p, e in self.entries().items() if e[0] == "100755"}, set(executable))
        passed = ([], sorted([*allowed, *not_code]))
        for name, skipped, overflow, expected in (
            ("listed as doc", {"doc": [*refused, *allowed], "not code": list(not_code)}, False,
             (sorted(refused), passed[1])),
            ("unlisted doc files", {"not code": list(not_code)}, True, (sorted(refused), passed[1])),
        ):
            with self.subTest(name):
                self.assertEqual(self.coverage(skipped, absent=tuple(files), overflow=overflow), expected)
        scripts = ["bin/run.command", "bin/x.ksh", "docs/install.sh", "guide/tool.txt", "src/install.md"]
        self.assertEqual(self.coverage({"not code": scripts}, absent=tuple(scripts)), (scripts, []))

    def agent_text(self) -> list[str]:
        return sorted(release_scope.agent_text(self.repo, self.entries(), self.kit()))

    def test_agent_text_rows(self) -> None:
        agent = {"kit/SKILL.md": "a", "kit/references/a.md": "a", "kit/docs/b.rst": "a", "kit/README.md": "a",
                 "kit/x/prompt.TXT": "a", "claude/agents/one.md": "a", "Agents/two.adoc": "a", ".codex/notes.md": "a",
                 "kit/docs/large.md": "x" * 40000, "agents.md": "a"}
        other = {"docs/usage.md": "a", "guide/a.md": "a", "kit/logo.svg": "a", "kit/tests/c.md": "a",
                 "tests/fixture/SKILL.md": "a", "tests/fixture/references/d.md": "a", "claude/agents/tool.toml": "a"}
        self.commit({**agent, **other})
        self.assertEqual(self.agent_text(), sorted(agent))
        self.assertEqual([p for p in self.planned()[0] if "/" in p], ["kit/docs/large.md"])
        for reason in ("doc", "not code", "lockfile"):
            with self.subTest(reason):
                self.assertEqual(self.coverage({reason: list(agent)}, absent=tuple(agent)), (sorted(agent), []))
        self.assertEqual(self.coverage(absent=tuple(agent), overflow=True), (sorted(agent), []))
        self.commit({"dev-loop.json": json.dumps({"audit_exempt": ["kit/*"]})})
        self.assertEqual(self.coverage(absent=tuple(agent))[0],
                         [".codex/notes.md", "Agents/two.adoc", "agents.md", "claude/agents/one.md"])

    def test_agent_text_of_a_skill_at_the_repo_root(self) -> None:
        self.commit({"skill.md": "a", "references/a.md": "a"})
        self.assertEqual(self.agent_text(), ["README.md", "references/a.md", "skill.md"])

    def test_agent_text_behind_names_and_links(self) -> None:
        links = {"linked/SKILL.md": "../body/skill-body", "CLAUDE.md": "docs/guide.md",
                 ".claude/commands/go.md": "../../docs/go.prompt", ".claude/skills/s": "../../tests/shared",
                 "tests/shared/more": "../../docs/more", ".codex/chain": "../alias", "alias": "hop", "hop": "docs/chain",
                 ".agents/through": "../dirlink/q.md", "dirlink": "docs/through", ".claude/case": "../Docs/Case.md",
                 ".claude/loop": "loop2", ".claude/loop2": "loop", ".claude/up": "../../x", ".claude/abs": "/docs/no.md",
                 "n/.claude": "../docs/home", "agents": "docs/team", "k/agents/logo.png": "../../docs/logo.png",
                 "k/agents/g.md": "../../docs/fake.png",
                 "docs/unread": "no.md", "tests/fixture/link": "../../docs/no.md"}
        named = ["tests/AGENTS.override.md", "docs/CLAUDE.local.md", "tests/x/GEMINI.md", "n/AGENT\u017f.md"]
        placed = ["f/x.md", "k/commands/run.mdc", "k/agents/prompt", "k/agents/a.mdx", "k/agents/b.markdown",
                  "k/agents/c.text", "k/agents/d.org", "linked/steps.md", "k/agents/bin.md", "k/agents/empty.md"]
        reached = ["body/skill-body", "docs/guide.md", "docs/go.prompt", "tests/shared/a.md", "docs/more/m.md",
                   "docs/chain/c.md", "docs/through/q.md", "docs/case.md", "docs/home/h.md", "docs/team/t.md", "docs/fake.png"]
        content = {**dict.fromkeys([*named, *placed, *reached], "a"), "f/\u017fKILL.md": "a", "k/agents/bin.md": "a\0",
                   "k/agents/empty.md": ""}
        other = ["docs/no.md", "docs/logo.png", "docs/more/m.py", "tests/shared/b.py", "tests/fixture/commands/x.md"]
        for link, target in links.items():
            (self.repo / link).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / link).symlink_to(target)
        self.git("add", "-f", *links)
        self.commit({**content, **dict.fromkeys(other, "a")})
        agent = sorted(content)
        self.assertEqual(self.agent_text(), agent)
        self.assertEqual([e for e in self.planned()[1] if e in agent or any(a.startswith(e + "/") for a in agent)], [])
        unreviewed, not_reviewed = self.coverage({"doc": agent}, absent=tuple(agent))
        self.assertEqual(unreviewed, [p for p in agent if p != "k/agents/empty.md"])
        self.assertIn("k/agents/empty.md", not_reviewed)

    def test_files_behind_a_harness_link_are_code(self) -> None:
        links = {".claude/hooks": "../tests/hooks", ".claude/settings.json": "../tests/fx/settings.json",
                 "tests/.claude": "home", "tests/hooks/more": "../more"}
        behind = ["tests/fx/settings.json", "tests/home/settings.json", "tests/hooks/h.sh", "tests/more/m.sh"]
        for link, target in links.items():
            (self.repo / link).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / link).symlink_to(target)
        self.git("add", "-f", *links)
        base = self.commit(dict.fromkeys(behind, "a"))
        excluded = self.planned()[1]
        self.assertEqual([p for p in behind if any(p == e or p.startswith(e + "/") for e in excluded)], [])
        self.assertEqual(self.coverage(absent=tuple(behind)), (behind, [".claude/hooks", ".claude/settings.json"]))
        self.assertEqual(self.agent_text(), [])
        head = self.commit(dict.fromkeys(behind, "b"))
        self.assertEqual(release.stale_paths(self.repo, base, head, False), behind)
        self.assertTrue(release.code_commit(self.repo, head, False))

    def test_more_doc_files_than_upstream_lists(self) -> None:
        names = [f"guide/{n}.md" for n in range(60)]
        self.commit(dict.fromkeys(names, "a"))
        for overflow, unreviewed in ((True, []), (False, sorted(names[50:]))):
            with self.subTest(overflow=overflow):
                got = self.coverage({"doc": names[:50]}, absent=tuple(names), overflow=overflow)
                self.assertEqual(got[0], unreviewed)

    def test_paths_with_spaces_and_accents(self) -> None:
        names = ["src/a b.py", "src/é.py"]
        self.commit(dict.fromkeys(names, "a = 1\n"))
        self.assertEqual(self.coverage(), ([], []))
        self.assertEqual(self.coverage(absent=tuple(names)), (names, []))

    def test_audit_exempt_is_read_at_the_commit(self) -> None:
        self.commit({"vendor/x.js": "x\n"})
        absent = {"skipped": {"vendored": ["vendor/x.js"]}, "absent": ("vendor/x.js",)}
        for name, committed, edited, covered in (
            ("glob", ["vendor/*"], None, True),
            ("working tree only", [], ["vendor/*"], False),
            ("not a glob of the file", ["vendor"], None, False),
            ("not a list of strings", ["vendor/*", " "], None, False),
        ):
            with self.subTest(name):
                self.commit({"dev-loop.json": json.dumps({"audit_exempt": committed})})
                if edited:
                    (self.repo / "dev-loop.json").write_text(json.dumps({"audit_exempt": edited}))
                expected = ([], ["vendor/x.js"]) if covered else (["vendor/x.js"], [])
                self.assertEqual(self.coverage(**absent), expected)

        head = self.git("rev-parse", "HEAD")
        for gitlink in ("deps/sub.md", "src/test/lib"):
            self.git("update-index", "--add", "--cacheinfo", f"160000,{head},{gitlink}")
        for committed, expected in (([], (["deps/sub.md", "src/test/lib"], [])),
                                    (["deps/*"], (["src/test/lib"], ["deps/sub.md"]))):
            with self.subTest(submodule=committed):
                self.commit({"dev-loop.json": json.dumps({"audit_exempt": committed})})
                self.assertEqual(self.coverage({"doc": ["deps/sub.md"]}), expected)


class ChangedCodeTests(UnitCase):
    def test_changed_paths(self) -> None:
        base = self.commit({"docs/x/SKILL.md": "a"})
        code = [".claude/skills/x/tests/run.sh", ".codex/README.md", "docs/x/new.md", "skills/test/SKILL.md", "tests/AGENTS.md"]
        plain = ["docs/guide.md", "docs/x/tests/a.md", "tests/fixture/SKILL.md", "tests/unit/test_a.py"]
        middle = self.commit(dict.fromkeys(plain, "a"))
        head = self.commit(dict.fromkeys(code, "a"))
        self.assertIsNone(release.stale_paths(self.repo, base, middle, False))
        self.assertEqual(release.stale_paths(self.repo, base, head, False), code)
        self.assertEqual([release.code_commit(self.repo, c, False) for c in (middle, head)], [False, True])

    def test_text_that_only_the_audited_commit_loads_is_code(self) -> None:
        base = self.commit({"docs/x/SKILL.md": "a", "docs/x/old.md": "a"})
        head = self.commit({"docs/x/SKILL.md": None, "docs/x/old.md": "b"})
        self.assertEqual(release.stale_paths(self.repo, base, head, False), ["docs/x/SKILL.md", "docs/x/old.md"])

    def test_link_that_makes_old_text_agent_text_is_code(self) -> None:
        base = self.commit({"docs/no.md": "a"})
        for link, expected in (("tests/AGENTS.md", ["tests/AGENTS.md"]), ("tests/plain.md", ["tests/plain.md"])):
            with self.subTest(link):
                self.git("reset", "-q", "--hard", base)
                (self.repo / link).symlink_to("../docs/no.md")
                self.git("add", link)
                self.assertEqual(release.stale_paths(self.repo, base, self.commit({}), False), expected)

    def test_changed_links_submodules_and_bytes_are_code(self) -> None:
        links = ("tests/gone", "tests/moved")
        (self.repo / "tests" / "gone").symlink_to("test_app.py")
        (self.repo / "tests" / "moved").symlink_to("test_app.py")
        self.git("add", *links)
        base = self.commit({"docs/x/SKILL.md": "a"})
        (self.repo / "tests" / "moved").unlink()
        (self.repo / "tests" / "moved").symlink_to("other.py")
        (self.repo / "tests" / "gone").unlink()
        self.git("add", "-A", *links)
        self.git("update-index", "--add", "--cacheinfo", f"160000,{base},tests/vendor")
        head = self.commit({})
        self.assertEqual(release.stale_paths(self.repo, base, head, False), [*links, "tests/vendor"])

        blob = self.git("rev-parse", f"{base}:docs/x/SKILL.md")
        subprocess.run(["git", "-C", str(self.repo), "update-index", "--add", "--cacheinfo", "100644", blob,
                        b"docs/x/caf\xe9.md"], check=True)
        self.assertEqual(release.stale_paths(self.repo, head, self.commit({}), False), ["docs/x/caf\ufffd.md"])


if __name__ == "__main__":
    unittest.main()
