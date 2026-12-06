"""Tests for garden_plan/inbox.py: Gardener and Deferred items, ids, groups, open rule, removal, ruling insert."""

from __future__ import annotations

import re
import unittest

import support  # noqa: F401
from garden_plan import inbox

RULING = "  - Ruling 2026-12-01: accept x"


def note(gardener: str = "", deferred: str = "", before: str = "", after: str = "") -> str:
    return f"{before}## Gardener\n{gardener}\n## Deferred\n{deferred}\n## Tail\n{after}"


class GardenInboxTests(unittest.TestCase):
    def test_items_and_closed_deferred(self) -> None:
        text = note("- a one\n- b two\n- c three\n", f"- 2026-11-01 (x): open\n- 2026-11-02 (y): closed\n{RULING}\n")
        items = inbox.parse(text)["items"]
        self.assertEqual(len(items), 4)
        self.assertEqual([i["source"] for i in items], ["gardener"] * 3 + ["deferred"])

    def test_prefix_and_duplicate_ids(self) -> None:
        a = inbox.item_key("- fix (2026-11-15): 2026-11-10, retro (ab): A")
        b = inbox.item_key("- 2026-11-10,  retro (ab):   A")
        self.assertEqual(a, b)
        self.assertRegex(a, r"^g-[0-9a-f]{12}$")
        text = note("- keep (2026-11-15): same\n- keep (2026-11-15): same\n- fix (2026-11-15, https://github.com/o/r/pull/7): other\n")
        items = inbox.parse(text)["items"]
        base = inbox.item_key("same")
        self.assertEqual([items[0]["id"], items[1]["id"]], [base, f"{base}-2"])
        self.assertEqual(items[0]["prefix"], {"verdict": "keep", "pr": None})
        self.assertEqual(items[0]["body"], "same")
        self.assertEqual(items[2]["prefix"], {"verdict": "fix", "pr": "https://github.com/o/r/pull/7"})
        self.assertEqual(items[2]["date"], None)

    def test_item_key_is_sha256(self) -> None:
        self.assertEqual(inbox.item_key("- fix (2026-11-15): a  b"), "g-c8687a08aa5d")

    def test_column_zero_fence_stays_in_deferred_item(self) -> None:
        head = "- 2026-11-01 (security, confirmed, v3.1.0): item x\n```\nfenced\n```\n"
        closed = note("", head + RULING + "\n")
        self.assertEqual(inbox.parse(closed)["items"], [])
        text = note("", head + "  - Ruling 2026-12-01: fix #9\n- 2026-11-02 (y): next\n")
        item = inbox.parse(text)["items"][0]
        self.assertEqual(item["text"], "2026-11-02 (y): next")
        opened = note("", head + "- 2026-11-02 (y): next\n")
        item = inbox.parse(opened)["items"][0]
        out = inbox.add_ruling(opened, item["id"], RULING)
        self.assertEqual(out, note("", head + RULING + "\n- 2026-11-02 (y): next\n"))

    def test_waive_any_format_and_fix_ruling(self) -> None:
        deferred = (
            "- 2026-11-01 (security, confirmed, a): one\n  - Ruling 2026-12-01: waive v3.2.0 x\n"
            "- 2026-10-24 (held-out-seal): free text\n"
            "- 2026-11-03 (security, confirmed, b): fixme\n  - Ruling 2026-12-01: fix #7\n"
        )
        parsed = inbox.parse(note("", deferred))
        self.assertEqual(len(parsed["items"]), 2)
        self.assertEqual(parsed["items"][1]["date"], "2026-10-24")
        self.assertEqual(len(parsed["fix_rulings"]), 1)
        fix = parsed["fix_rulings"][0]
        self.assertEqual(fix["issue"], 7)
        self.assertEqual(fix["text"], "2026-11-03 (security, confirmed, b): fixme")
        self.assertRegex(fix["id"], r"^g-")

    def test_group_items_and_removal(self) -> None:
        group = "- 2026-11-15, x review wave:\n  - first\n  - second\n"
        text = note(group + "- solo\n")
        items = inbox.parse(text)["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["group"], "2026-11-15, x review wave:")
        self.assertEqual(items[1]["date"], "2026-11-15")
        self.assertIsNone(items[2]["group"])
        self.assertEqual(inbox.remove(text, {items[0]["id"], items[1]["id"]}), note("- solo\n"))
        self.assertEqual(inbox.remove(text, {items[0]["id"]}), note("- 2026-11-15, x review wave:\n  - second\n- solo\n"))

    def test_remove_keeps_other_bytes(self) -> None:
        text = note("- keep\n- cut\n    cont\n- tail\n", "- 2026-11-01 (x): d\n", before="intro\n\n", after="outro\n")
        cut = next(i for i in inbox.parse(text)["items"] if i["text"] == "cut")
        self.assertEqual(inbox.remove(text, {cut["id"]}), text.replace("- cut\n    cont\n", ""))

    def test_add_ruling_after_last_line(self) -> None:
        deferred = "- 2026-11-01 (x): one\n  more\n\n- 2026-11-02 (y): two\n"
        text = note("", deferred)
        item = inbox.parse(text)["items"][0]
        line = "  - Ruling 2026-12-02: close fixed by https://github.com/o/r/pull/7"
        out = inbox.add_ruling(text, item["id"], line)
        self.assertEqual(out, note("", f"- 2026-11-01 (x): one\n  more\n{line}\n\n- 2026-11-02 (y): two\n"))
        self.assertEqual([i["text"] for i in inbox.parse(out)["items"]], ["2026-11-02 (y): two"])

    def test_real_note_shapes(self) -> None:
        deferred = (
            "- 2026-11-01 (security, confirmed, a): fenced\n  ```\n" + RULING + "\n  ```\n"
            "### Release audit Run 2\n"
            "- [ ] 2026-11-02 (security, confirmed, b): box\n"
            "- 2026-11-03 (security, confirmed, c): legacy\n  - Ruling 2026-12-01: accept rc.2 only\n"
            "- 2026-11-04 (security, confirmed, d): order\n  - Ruling 2026-12-05: fix #3\n  - Ruling 2026-12-01: accept y\n"
        )
        text = note("- g1\n- g2\n", deferred).replace("\n", "\r\n")
        parsed = inbox.parse(text)
        self.assertEqual(len(parsed["items"]), 6)
        self.assertEqual(parsed["fix_rulings"], [])
        out = inbox.remove(text, {parsed["items"][0]["id"]})
        self.assertEqual(out, text.replace("- g1\r\n", ""))


if __name__ == "__main__":
    unittest.main()
