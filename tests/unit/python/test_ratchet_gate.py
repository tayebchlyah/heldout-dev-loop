"""`gate --summary` `ratchet`: the read side and the gate rules, over seeded records."""

from __future__ import annotations

from ratchet_fixtures import BASE, RatchetRepo
from test_devloop import git

import ratchet


def item(id: str, seconds: float, rule: str, limit: float, baseline: float | None = None) -> dict:
    return {"id": id, "seconds": seconds, "baseline": baseline, "rule": rule, "limit": limit}


class GateRatchetTests(RatchetRepo):
    def on_branch(self, times: dict = BASE) -> None:
        self.seed("gate", times, "main")
        self.branch()

    def test_new_test_limits(self) -> None:
        self.on_branch()
        code, out = self.gate({**BASE, "n_new": 3.0})
        ratchet = out["ratchet"]
        self.assertEqual((code, out["exit"], ratchet["ok"], ratchet["state"]), (1, 0, False, "checked"))
        self.assertEqual(ratchet["red"], [item("n_new", 3.0, "unmarked", 2)])
        self.assertEqual((ratchet["growth"]["share"], ratchet["growth"]["ok"], ratchet["reason"]), (0.02, True, "red"))
        code, out = self.gate({**BASE, "n_slow_new": 3.0})
        self.assertEqual((code, out["ratchet"]["red"], out["ratchet"]["ok"]), (0, [], True))
        code, out = self.gate({**BASE, "n_slow_new": 11.0})
        self.assertEqual((code, out["ratchet"]["red"]), (1, [item("n_slow_new", 11.0, "marked", 10)]))
        code, out = self.gate({**BASE, "n_new": 31.0})
        self.assertEqual(out["ratchet"]["red"], [item("n_new", 31.0, "max", 30)])

    def test_load_factor(self) -> None:
        self.on_branch()
        code, out = self.gate({**{k: v * 2 for k, v in BASE.items()}, "n_new": 3.0})
        self.assertEqual((code, out["ratchet"]["factor"], out["ratchet"]["ok"]), (0, 2.0, True))
        nine = {**{c: 1.0 if c in "abcdefghi" else 0.05 for c in "abcdefghijkl"}}
        self.seed("gate", nine, "main")
        code, out = self.gate({**{k: v * 2 for k, v in nine.items()}, "n_new": 3.0})
        self.assertEqual((code, out["ratchet"]["factor"]), (1, 1.0))

    def test_grown_test(self) -> None:
        self.on_branch()
        code, out = self.gate({**BASE, "m": 61.0})
        self.assertEqual((code, out["ratchet"]["red"]), (1, [item("m", 61.0, "max", 30, 40.0)]))
        code, out = self.gate({**BASE, "m": 55.0})
        self.assertEqual(out["ratchet"]["red"], [])

    def test_growth_and_waiver(self) -> None:
        self.on_branch()
        new = {**BASE, "n1_slow": 4.0, "n2_slow": 4.0, "n3_slow": 4.0}
        code, out = self.gate(new)
        growth = out["ratchet"]["growth"]
        self.assertEqual((code, out["ratchet"]["red"], out["ratchet"]["ok"], out["ratchet"]["reason"]),
                         (1, [], False, "growth"))
        self.assertEqual((growth["share"], growth["limit"], growth["ok"], growth["waived"]), (0.079, 0.03, False, None))
        self.commit("x", trailer="new subsystem")
        code, out = self.gate(new)
        self.assertEqual((code, out["ratchet"]["growth"]["waived"], out["ratchet"]["ok"]), (0, "new subsystem", True))
        self.seed("gate", {k: 0.0 for k in BASE}, "main")
        code, out = self.gate({c: 1.0 for c in "abcdefghijkl"})
        self.assertEqual((code, out["ratchet"]["growth"]["share"], out["ratchet"]["ok"]), (0, 0.0, True))

    def test_config_at_main_ref(self) -> None:
        self.on_branch()
        branch = '{"version": "3.0.0", "commands": {"gate": "sh run.sh"}, "test_time": {"gate": {"unmarked": 5}}}'
        (self.repo / "dev-loop.json").write_text(branch)
        git(self.repo, "commit", "-q", "-am", "branch config")
        code, out = self.gate({**BASE, "n_new": 3.0})
        self.assertEqual((code, out["ratchet"]["red"]), (1, [item("n_new", 3.0, "unmarked", 2)]))
        main = '{"version": "3.0.0", "commands": {"gate": "sh run.sh"}, "test_time": %s}'
        rows = [('{"gate": {"max": -1}}', "test_time.gate.max"), ('{"gate": {"max": true}}', "test_time.gate.max"),
                ('{"gate": {"max": "2"}}', "test_time.gate.max"), ('{"gate": {"max": 0}}', "test_time.gate.max"),
                ('{"gate": {"max": NaN}}', "test_time.gate.max"),
                ('{"acceptance": {"max": Infinity}}', "test_time.acceptance.max"),
                ('{"gate": {"unmarkd": 2}}', "test_time.gate.unmarkd"), ("[]", "test_time")]
        for value, key in rows:
            with self.subTest(value=value):
                self.main_config(raw=main % value)
                code, out = self.gate(BASE)
                ratchet = out["ratchet"]
                self.assertEqual((code, ratchet["state"], ratchet["ok"]), (1, "error", False))
                self.assertIn(key, ratchet["reason"])
        self.main_config(raw=main % "false")
        code, out = self.gate({**BASE, "n_new": 3.0})
        self.assertEqual((code, out["ratchet"]["state"], out["ratchet"]["reason"]), (0, "skipped", "off"))
        self.main_config(raw="{")
        code, out = self.gate({**BASE, "n_new": 3.0})
        self.assertEqual(out["ratchet"]["red"], [item("n_new", 3.0, "unmarked", 2)])

    def test_states(self) -> None:
        code, out = self.gate(None)
        self.assertEqual((out["ratchet"]["state"], out["ratchet"]["reason"]), ("skipped", "no-junit"))
        code, out = self.gate({"x": 31.0, "m": 40.0, "a": 1.0})
        ratchet = out["ratchet"]
        self.assertEqual((code, ratchet["state"], ratchet["ok"], ratchet["red"]), (0, "no-baseline", True, []))
        self.assertEqual((ratchet["factor"], ratchet["baseline"], ratchet["reason"]), (None, None, None))
        self.assertEqual(ratchet["attention"], [{"id": "m", "seconds": 40.0, "rule": "max", "limit": 30},
                                                {"id": "x", "seconds": 31.0, "rule": "max", "limit": 30}])
        git(self.repo, "update-ref", "-d", "refs/remotes/origin/main")
        git(self.repo, "branch", "-m", "main", "trunk")
        for exit in (0, 1):
            code, out = self.gate({"x": 31.0}, exit=exit)
            self.assertEqual((code, out["exit"]), (exit, exit))
            self.assertEqual((out["ratchet"]["state"], out["ratchet"]["reason"]), ("skipped", "no-main-ref"))

    def test_lookup_walks_ancestors(self) -> None:
        self.seed("gate", BASE)
        m_tree = self.tree("main")
        (self.repo / "two.txt").write_text("M2\n")
        git(self.repo, "add", "two.txt")
        git(self.repo, "commit", "-q", "-m", "M2")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.branch()
        code, out = self.gate({**BASE, "n_new": 3.0})
        self.assertEqual((out["ratchet"]["state"], out["ratchet"]["baseline"]["tree"]), ("checked", m_tree))
        (self.store("gate") / f"{self.tree('main')}.json").write_text("{")
        code, out = self.gate({**BASE, "n_new": 3.0})
        self.assertEqual(out["ratchet"]["baseline"]["tree"], m_tree)

    def test_junit_reading(self) -> None:
        self.on_branch()
        skipped = "<testsuite><testcase name='s_new' time='50'><skipped/></testcase>" \
                  "<testcase name='b_new' time='x'/><testcase name='n_new' time='1'/></testsuite>"
        retry = "<testsuite><testcase name='n_new' time='3'/></testsuite>"
        code, out = self.gate(BASE, raw=(skipped, retry))
        self.assertEqual(out["ratchet"]["red"], [item("n_new", 3.0, "unmarked", 2)])

    def test_skipped_at_baseline_is_not_new(self) -> None:
        self.seed("gate", BASE, "main", skipped=["d_one", "d_two"])
        self.branch()
        code, out = self.gate({**BASE, "d_one": 23.7, "d_two": 31.0, "n_new": 3.0})
        ratchet = out["ratchet"]
        self.assertEqual((code, ratchet["state"], ratchet["ok"]), (1, "checked", False))
        self.assertEqual(ratchet["red"], [item("n_new", 3.0, "unmarked", 2)])
        self.assertEqual(ratchet["attention"], [{"id": "d_two", "seconds": 31.0, "rule": "max", "limit": 30}])
        self.assertEqual((ratchet["growth"]["share"], ratchet["growth"]["ok"]), (0.02, True))

    def test_skipped_in_run_leaves_the_baseline_sum(self) -> None:
        self.seed("gate", {**BASE, "d_one": 40.0}, "main")
        self.branch()
        run = {**BASE, "n1_slow": 4.0, "n2_slow": 4.0, "n3_slow": 4.0}
        code, out = self.gate(run, raw=("<testsuite><testcase name='d_one' time='0'><skipped/></testcase></testsuite>",))
        growth = out["ratchet"]["growth"]
        self.assertEqual((code, growth["share"], growth["ok"]), (1, 0.079, False))

    def test_growth_delta_rows(self) -> None:
        self.branch()
        rows = [
            ("noise on known ids", BASE, {**BASE, **{c: 1.5 for c in "abcdef"}}, 0.0, True),
            ("new ids under the floor", BASE, {**BASE, "n1_slow": 2.0, "n2_slow": 2.0, "n3_slow": 2.0}, 0.039, True),
            ("new ids over the floor", BASE, {**BASE, "n1_slow": 4.0, "n2_slow": 4.0, "n3_slow": 4.0}, 0.079, False),
            ("leaf ids only", {**BASE, "p": 4.0, "p/sub": 4.0},
             {**BASE, "p": 4.0, "p/sub": 4.0, "q": 4.0, "q/sub": 4.0}, 0.026, True),
            ("deleted id", BASE, {k: v for k, v in BASE.items() if k != "k"}, -0.007, True),
            ("id split into subtests", {**BASE, "pkg::TestA": 20.0},
             {**BASE, "pkg::TestA": 20.0, **{f"pkg::TestA/s{n}": 5.0 for n in range(1, 5)}}, 0.0, True),
            ("grown known id", BASE, {**BASE, "w": 160.0}, 0.395, False),
        ]
        for name, seed, run, share, ok in rows:
            with self.subTest(name):
                self.seed("gate", seed, "main")
                self.reports(run)
                out = ratchet.check("gate", self.repo, self.junit, "refs/remotes/origin/main")
                self.assertEqual((out["growth"]["share"], out["growth"]["ok"]), (share, ok))
        self.assertEqual((out["reason"], [r["id"] for r in out["red"]]), ("red", ["w"]))
    def test_bad_skipped_passes_the_record_over(self) -> None:
        self.branch()
        for bad in ("d_one", [1]):
            with self.subTest(skipped=bad):
                self.seed("gate", BASE, "main", skipped=bad)
                code, out = self.gate({**BASE, "d_one": 23.7})
                self.assertEqual(out["ratchet"]["state"], "no-baseline")

    def test_near_rows(self) -> None:
        self.on_branch()
        rows = [({"n_new": 1.8}, [{"id": "n_new", "seconds": 1.8, "rule": "unmarked", "limit": 2}]),
                ({"n_new": 1.4}, []),
                ({"n_slow_new": 8.0}, [{"id": "n_slow_new", "seconds": 8.0, "rule": "marked", "limit": 10}]),
                ({"n_new": 3.0}, [])]
        for row, near in rows:
            with self.subTest(row=row):
                self.reports({**BASE, **row})
                out = ratchet.check("gate", self.repo, self.junit, "refs/remotes/origin/main")
                self.assertEqual(out["near"], near)

    def test_go_cached_package(self) -> None:
        self.on_branch()
        xml = "<testsuite><testcase classname='example.com/m/a' name='TestA' time='50'/></testsuite>"
        code, out = self.gate(BASE, raw=(xml,), env={"RATCHET_LOG": "ok  \texample.com/m/a\t(cached)"})
        ratchet_out = out["ratchet"]
        self.assertEqual((code, ratchet_out["red"], ratchet_out["cached"], ratchet_out["near"]),
                         (0, [], ["example.com/m/a"], []))
        self.assertNotIn("example.com/m/a::TestA", [a["id"] for a in ratchet_out["attention"]])
        log = self.root / "gate.log"
        rows = [("\u2713  a (cached)", ["a"], []), ("PASS a (cached)", ["a"], []),
                ("(cached) a", [], ["example.com/m/a::TestA"]), (None, [], ["example.com/m/a::TestA"])]
        for line, cached, red in rows:
            with self.subTest(line=line):
                self.reports(BASE, raw=(xml,))
                if line is not None:
                    log.write_text(line + "\n")
                out = ratchet.check("gate", self.repo, self.junit, "refs/remotes/origin/main",
                                    log if line is not None else None)
                self.assertEqual((out["cached"], [r["id"] for r in out["red"]]), (cached, red))
        two = "<testsuite><testcase classname='example.com/mod/util' name='TestU' time='50'/>" \
              "<testcase classname='example.com/mod/internal/util' name='TestI' time='50'/></testsuite>"
        rows = [("✓  util (cached)", ["util"], ["example.com/mod/internal/util::TestI"]),
                ("fetch foo (cached)", [], ["example.com/mod/internal/util::TestI", "example.com/mod/util::TestU"])]
        for line, cached, red in rows:
            with self.subTest(line=line):
                self.reports(BASE, raw=(two,))
                log.write_text(line + "\n")
                out = ratchet.check("gate", self.repo, self.junit, "refs/remotes/origin/main", log)
                self.assertEqual((out["cached"], sorted(r["id"] for r in out["red"])), (cached, red))
