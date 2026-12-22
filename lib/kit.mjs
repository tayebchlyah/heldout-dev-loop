import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

export const CLAUDE_AGENTS = ['implementer.md', 'spec-tester.md']
export const CLAUDE_HOOKS = ['gate.sh', 'gate-snapshot.sh', 'tree-hash.sh', 'git-pin.sh', 'deny-path.sh', 'deny-acceptance-to-subagents.sh', 'git-guard.sh', 'git-guard.py', 'shell_text.py', 'board.sh', 'seal.sh', 'deny-ask.sh', 'pause.sh', 'worktree-wall.sh']
export const KIT_CODEX_AGENTS = [
  'implementer.toml', 'spec-tester.toml', 'task-reviewer.toml',
  'final-reviewer.toml', 'security-reviewer.toml', 'planner.toml',
]
export const CODEX_HOOKS = ['gate.sh', 'git-pin.sh', 'sandbox.py', 'common.py', 'macos.py', 'macos_policy.py', 'deny-path.sh', 'git-guard.sh', 'git-guard.py', 'shell_text.py', 'session-start.sh', 'board.sh', 'seal.sh', 'acceptance-wall.sh']

const SKILL_PATH = '.agents/skills/dev-loop'
// Each folder `skills/<name>/` of the package goes to `.agents/skills/<name>/`, for every harness.
export const KIT_SKILLS = ['pause', 'continue', 'release-audit', 'garden', 'release', 'release-notes']
const LINKS = ['dev-loop', ...KIT_SKILLS].map((name) => ({ path: `.claude/skills/${name}`, target: `../../.agents/skills/${name}` }))

// A global hook command is `~/.claude/hooks/<script><args>` or
// `<home>/.codex/hooks/<script><args>`, where <home> is either rendered or
// still the raw `{{HOME}}` token. Any other command (the Claude SessionStart
// one-liner) has no hook path and stays as it is.
const HOOK_COMMAND = /^(\S+)\/\.(claude|codex)\/hooks\/([\w.-]+)(.*)$/s

const CLAUDE_PREFIX = '${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}'

// The fill CLI goes into each Codex command inside single quotes, so it must hold none (#227). Read on first use:
// a kit source that only builds the kit (no Codex command) needs no fill file.
let codexFill
function codexFillText() {
  if (codexFill === undefined) {
    const text = readFileSync(new URL('./codex_fill.py', import.meta.url), 'utf8').replace(/\n$/, '')
    if (text.includes("'")) throw new Error('lib/codex_fill.py must hold no single quote')
    codexFill = text
  }
  return codexFill
}

// A Codex command runs its script from the kit copy named by the MANIFEST hash H (#227). With no copy yet, it fills
// the copy from the main checkout of the hook process cwd (the first worktree; a bare one gives none) when every
// byte matches H, else the walls block and the rest warn.
const CODEX_KIT_HEAD = /^f="\$\{CODEX_HOME:-\$HOME\/\.codex\}\/dev-loop\/kit\/[0-9a-f]{64}\/\.dev-loop\/hooks\/codex\//
const CODEX_KIT_MAIN = `"; k=\${f%/.dev-loop/*}; m=$(git worktree list --porcelain 2>/dev/null | awk 'NR==1{w=substr($0,10)} /^bare$/{w=""} /^$/{exit} END{print w}'); `
const CODEX_KIT_MISSING = '[ -f "$f" ] || { echo "Blocked: dev-loop hook script missing: $f" >&2; exit 2; }; '
const CODEX_KIT_RUN = 'KIT_ROOT=$k KIT_MAIN=$m exec sh "$f"'
const CODEX_WALLS = ['git-guard.sh', 'acceptance-wall.sh']
const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const CODEX_KIT_TAIL = new RegExp(`^${escape(CODEX_KIT_MAIN)}\\[ -d "\\$k" \\] \\|\\| python3 -I -c '[^']*' [a-z]+ "\\$k" "\\$m" \\|\\| exit \\d+; `
  + `(?:${escape(CODEX_KIT_MISSING)})?${escape(CODEX_KIT_RUN)}`)

function codexKitCommand(hash, script, args) {
  const wall = CODEX_WALLS.includes(script)
  const [mode, code] = wall ? ['block', 2] : script === 'session-start.sh' ? ['session', 0] : ['warn', 0]
  return `f="\${CODEX_HOME:-$HOME/.codex}/dev-loop/kit/${hash}/.dev-loop/hooks/codex/${script}${CODEX_KIT_MAIN}`
    + `[ -d "$k" ] || python3 -I -c '${codexFillText()}' ${mode} "$k" "$m" || exit ${code}; ${wall ? CODEX_KIT_MISSING : ''}${CODEX_KIT_RUN}${args}`
}

// The heads of earlier Codex commands (#158, #200, #212, #222): the main checkout each one found.
const OLD_CODEX_PREFIXES = ['$(git rev-parse --show-toplevel)', "$(git worktree list --porcelain | sed -n '1s/^worktree //p')",
  `$(git worktree list --porcelain | awk 'NR==1{w=substr($0,10)} /^bare$/{w=""} /^$/{exit} END{print w}')`,
  `$(d=$(pwd -P) m= i=; while :; do if [ -e "$d/.git" ]; then w=$(git -C "$d" worktree list --porcelain | awk 'NR==1{w=substr($0,10)} /^bare$/{w=""} /^$/{exit} END{print w}'); { [ -z "$i" ] || [ -d "$w/.dev-loop" ]; } && m=$w; i=1; fi; [ "$d" = / ] && break; d=\${d%/*}; d=\${d:-/}; done; printf %s "$m")`,
  `$(d=$(pwd -P) m= i=; while :; do if [ -e "$d/.git" ]; then w=$(git -C "$d" worktree list --porcelain | awk 'NR==1{w=substr($0,10)} /^bare$/{w=""} /^$/{exit} END{print w}'); { [ -z "$i" ] || { [ -d "$w/.dev-loop" ] && grep -qsF "[hooks.state.\\"$w/.codex/hooks.json:" "\${CODEX_HOME:-$HOME/.codex}/config.toml"; }; } && m=$w; i=1; fi; [ "$d" = / ] && break; d=\${d%/*}; d=\${d:-/}; done; printf %s "$m")`,
  `$(d=$(pwd -P) m= i=; while :; do if [ -e "$d/.git" ]; then w=$(git -C "$d" worktree list --porcelain | awk 'NR==1{w=substr($0,10)} /^bare$/{w=""} /^$/{exit} END{print w}'); if [ -z "$i" ]; then m=$w; elif [ -d "$w/.dev-loop" ] && git -C "$d" worktree list --porcelain | sed -n 's/^worktree //p' | { while IFS= read -r p; do [ "$(cd "$p" 2>/dev/null && pwd -P)" = "$d" ] && exit 0; done; exit 1; } && sed -n -E 's|^[[]hooks[.]state[.]"(/.*)/[.]codex/hooks[.]json:[^"]*"[]][[:space:]]*$|\\1|p' "\${CODEX_HOME:-$HOME/.codex}/config.toml" 2>/dev/null | { while IFS= read -r p; do [ "$(cd "$p" 2>/dev/null && pwd -P)" = "$w" ] && exit 0; done; exit 1; }; then m=$w; fi; i=1; fi; [ "$d" = / ] && break; d=\${d%/*}; d=\${d:-/}; done; printf %s "$m")`]

const CODEX_GUARD = '"; [ -x "$f" ] || { echo "Blocked: dev-loop hook script missing: $f" >&2; exit 2; }; '
const CODEX_RUN = 'exec "$f"'

export function projectCommand(command, manifestHash) {
  const match = HOOK_COMMAND.exec(command)
  if (!match) return command
  const [, home, harness, script, args] = match
  if (harness === 'claude') return home === '~' ? `"${CLAUDE_PREFIX}/.dev-loop/hooks/claude/${script}"${args}` : command
  if (!/^[0-9a-f]{64}$/.test(manifestHash ?? '')) throw new Error('Codex hook command needs the 64-hex MANIFEST hash')
  return codexKitCommand(manifestHash, script, args)
}

// Each head a kit command starts with; a Codex one, from any version (#158, #200, #227).
const HOOK_HEADS = [['claude', `"${CLAUDE_PREFIX}/.dev-loop/hooks/claude/`],
  ...OLD_CODEX_PREFIXES.flatMap((prefix) => [['codex', `"${prefix}/.dev-loop/hooks/codex/`], ['codex', `f="${prefix}/.dev-loop/hooks/codex/`]])]

function hookHead(command) {
  const kit = CODEX_KIT_HEAD.exec(command)?.[0]
  if (kit) return { harness: 'codex', length: kit.length }
  const found = HOOK_HEADS.find(([, start]) => command.startsWith(start))
  return found && { harness: found[0], length: found[1].length }
}

// The script and arguments of a Codex kit command, any version (#158, #200, #227): the
// upgrade replaces a command with the same key. A user command (another head, or other
// text than a kit tail between the script and its arguments) has none.
export function codexHookKey(command) {
  const head = hookHead(command)
  const script = head?.harness === 'codex' && /^([\w.-]+)"/.exec(command.slice(head.length))?.[1]
  if (!script) return null
  const rest = command.slice(head.length + script.length)
  const tail = CODEX_KIT_TAIL.exec(rest)?.[0]
  if (rest.startsWith(CODEX_GUARD + CODEX_RUN)) return `${script}"${rest.slice(CODEX_GUARD.length + CODEX_RUN.length)}`
  if (tail) return `${script}"${rest.slice(tail.length)}`
  if (rest.startsWith('"; ') || CODEX_KIT_HEAD.test(command)) return null
  return `${script}"${rest.slice(1)}`
}

// The hook commands of a JSON hooks file that run a dev-loop project hook
// script (the form projectCommand writes) missing from `kitPaths`.
export function droppedHookCommands(text, kitPaths) {
  const commands = []
  for (const groups of Object.values(JSON.parse(text).hooks ?? {})) {
    if (!Array.isArray(groups)) continue
    for (const group of groups) {
      if (!Array.isArray(group?.hooks)) continue
      for (const hook of group.hooks) {
        if (typeof hook?.command !== 'string') continue
        const head = hookHead(hook.command)
        const script = head && /^([\w.-]+)"/.exec(hook.command.slice(head.length))?.[1]
        if (script && !kitPaths.has(`.dev-loop/hooks/${head.harness}/${script}`)) commands.push(hook.command)
      }
    }
  }
  return commands
}

// The project command holds double quotes, so a rewritten frontmatter value
// moves to a YAML single-quoted string (the commands hold no single quote).
function rewriteAgent(text) {
  return text.replace(/^(\s*command: )"(.*)"$/gm, (line, key, command) => {
    const next = projectCommand(command)
    return next === command ? line : `${key}'${next}'`
  })
}

function isExecutable(path) {
  return (statSync(path).mode & 0o111) !== 0
}

function walk(dir, relative = '') {
  const files = []
  for (const entry of readdirSync(join(dir, relative), { withFileTypes: true })) {
    const path = relative ? `${relative}/${entry.name}` : entry.name
    if (entry.isDirectory()) {
      if (entry.name !== '__pycache__') files.push(...walk(dir, path))
    } else if (!entry.name.endsWith('.pyc') && entry.name !== '.DS_Store') {
      files.push(path)
    }
  }
  return files
}

function kitFile(source, path, rewrite = (text) => text) {
  return { path, content: rewrite(readFileSync(source, 'utf8')), executable: isExecutable(source) }
}

export function buildKit({ packageRoot, harnesses }) {
  const skillRoot = join(packageRoot, 'skill')
  const files = walk(skillRoot)
    .map((path) => kitFile(join(skillRoot, path), `${SKILL_PATH}/${path}`))
  for (const name of KIT_SKILLS) {
    const root = join(packageRoot, 'skills', name)
    files.push(...walk(root).map((path) => kitFile(join(root, path), `.agents/skills/${name}/${path}`)))
  }

  if (harnesses.includes('claude')) {
    for (const name of CLAUDE_AGENTS) {
      files.push(kitFile(join(packageRoot, 'claude', 'agents', name), `.claude/agents/${name}`, rewriteAgent))
    }
    for (const name of CLAUDE_HOOKS) {
      files.push(kitFile(join(packageRoot, 'claude', 'hooks', name), `.dev-loop/hooks/claude/${name}`))
    }
  }

  if (harnesses.includes('codex')) {
    for (const name of KIT_CODEX_AGENTS) {
      files.push(kitFile(join(packageRoot, 'codex', 'agents', name), `.codex/agents/${name}`))
    }
    for (const name of CODEX_HOOKS) {
      files.push(kitFile(join(packageRoot, 'codex', 'hooks', name), `.dev-loop/hooks/codex/${name}`))
    }
    files.push(kitFile(join(packageRoot, 'codex', 'rules', 'default.rules'), '.codex/rules/dev-loop.rules'))
  }

  return { files, links: harnesses.includes('claude') ? LINKS.map((link) => ({ ...link })) : [] }
}

function rewriteHooks(text, manifestHash) {
  const fragment = JSON.parse(text)
  for (const groups of Object.values(fragment.hooks ?? {})) {
    for (const group of groups) {
      for (const hook of group.hooks ?? []) {
        if (typeof hook.command === 'string') hook.command = projectCommand(hook.command, manifestHash)
      }
    }
  }
  return `${JSON.stringify(fragment, null, 2)}\n`
}

// The Claude setup contract for a repo (skill/references/claude.md): the walls
// check_setup.py requires in the project .claude/settings.json. Project only:
// the global fragment must not deny these agents in every repository.
const CLAUDE_REPO_CONTRACT = {
  deny: ['Agent(caveman:cavecrew-reviewer)', 'Agent(caveman:cavecrew-builder)', 'Agent(caveman:cavecrew-investigator)'],
  env: { ENABLE_STOP_REVIEW: '0', ENABLE_COMMIT_REVIEW: '0', SG_PUSH_SWEEP: '0', CLAUDE_CODE_ENABLE_TODO_TOOLS: '1' },
}

function rewriteClaudeSettings(text) {
  const fragment = JSON.parse(rewriteHooks(text))
  fragment.permissions = { ...fragment.permissions, deny: [...(fragment.permissions?.deny ?? []), ...CLAUDE_REPO_CONTRACT.deny] }
  fragment.env = { ...fragment.env, ...CLAUDE_REPO_CONTRACT.env }
  return `${JSON.stringify(fragment, null, 2)}\n`
}

export function projectFragments({ packageRoot, harnesses, manifestHash }) {
  const actions = []
  if (harnesses.includes('claude')) {
    actions.push({
      kind: 'merge-json',
      merge: 'settings',
      source: join(packageRoot, 'claude', 'settings.fragment.json'),
      target: '.claude/settings.json',
      rewrite: rewriteClaudeSettings,
    })
  }
  if (harnesses.includes('codex')) {
    actions.push({
      kind: 'merge-json',
      merge: 'hooks',
      source: join(packageRoot, 'codex', 'hooks.fragment.json'),
      target: '.codex/hooks.json',
      rewrite: (text) => rewriteHooks(text, manifestHash),
    })
    actions.push({
      kind: 'merge-toml',
      source: join(packageRoot, 'codex', 'config.permissions.toml'),
      target: '.codex/config.toml',
      rewrite: (text) => text,
    })
  }
  return actions
}
