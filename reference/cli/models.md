# models

- `models --harness claude|codex [--role <role>] [--repo <path>]`: the model and effort of each dev-loop role for one harness. `--repo` default: the cwd.
- Layers, each overriding the one before field by field: `skill/models.json` (kit), then `models` of `dev-loop.json` at the main ref (`refs/remotes/origin/main`, else `refs/heads/main`; a branch copy is never read; no main ref or no file there: no layer), then `models` of `dev-loop.local.json` in the main worktree (absent: no layer).
- Shape: `models.<harness>.<role> = {"model": <str>|null, "effort": <str>|null}`. Both fields optional. A missing field keeps the value of the layer before. `null` sets the value to null: no override (Claude `model`: the agent frontmatter, else the parent model; Codex `model`: the parent model; effort: the CLI default).
- Roles: Claude `shaping`, `delivery`, `planner`, `spec_tester`, `implementer`, `reviewer`, `security_verifier`, `layout_check`, `build`. Codex: the same without `security_verifier` and `layout_check`.
- Values: Claude `model` `opus`, `sonnet`, `haiku`, `fable` (aliases only). Codex `model` matches `^[a-z0-9][a-z0-9._-]{0,63}$`. Claude effort `low`, `medium`, `high`, `xhigh`, `max`; Codex effort the same plus `ultra`. Any other harness, role, key or value is a bad configuration.
- Output, exit 0: `{"harness": <h>, "roles": {<role>: {"model": <str>|null, "effort": <str>|null, "source": {"model": "kit"|"project"|"local"|null, "effort": ...}}}}`, roles in the order above. `source` names the last layer that set the field; null: no layer sets it. `--role`: only that role in `roles`.
- Exit 1, bad configuration in any layer: `{"error": "bad-config", "file": "dev-loop.json"|"dev-loop.local.json", "detail": <dotted path and rule, and where>}`. A layer file that is not valid JSON or not an object is a bad configuration too.
- Exit 2: usage error, or `--role` not a role of the harness (`{"error": "unknown role <r> for <h>"}`).

## Installer entry

`python3 skill/scripts/models.py --install [--config <dev-loop.json>]`: stdout `{"codex": {<role>: {"model", "effort"}}}` from the kit and the file's `models` (the working tree file; never the local file). Exit 1 on a bad value, stderr `models in dev-loop.json is invalid: <detail>`. `init` and `upgrade` call it (one copy of the rules).

## Callers

- `check_setup.py` (bad value, Codex agent drift, local Codex role and Fable notices), `status` (`model.want`, `effort.want`), `build start` (the `build` role), the installer (Codex agent files), and the controller (each Agent call passes its role values).
