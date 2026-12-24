/**
 * Preload of the unit planner of the `security-audit` skill: `node --require <this file> <skill>/unit-review/plan-units.cjs
 * ... --out <work>/plan`. The planner then reviews each path of the JSON list `<work>/agent-text.json`, which
 * `release-plan --mode unit` writes; it skips a Markdown file as a document otherwise, also one that `--scope` names.
 * Only that skip by name is lifted: a listed file whose content the planner takes for generated, binary or a Git LFS
 * pointer is still skipped, and `release-record` refuses the run.
 */
"use strict";
const fs = require("node:fs");
const path = require("node:path");

const [, script, ...args] = process.argv;
const packet = require(path.join(fs.realpathSync(script), "..", "..", "diff-review", "build-packet.cjs"));
const { classify, ALWAYS_REVIEW } = packet;
if (typeof classify !== "function" || !(ALWAYS_REVIEW instanceof RegExp)) {
  throw new Error("agent-text: this security-audit skill has another file classifier");
}
const listed = new Set(JSON.parse(fs.readFileSync(path.join(args[args.indexOf("--out") + 1], "..", "agent-text.json"), "utf8")));
packet.classify = (file) => (listed.has(file.path) ? { role: "review", reason: null } : classify(file));
packet.ALWAYS_REVIEW = { test: (file) => listed.has(file) || ALWAYS_REVIEW.test(file) };
