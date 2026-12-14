import { execFileSync } from 'node:child_process'
import { join } from 'node:path'

export const AGENT_ROLES = {
  'planner.toml': 'planner',
  'spec-tester.toml': 'spec_tester',
  'implementer.toml': 'implementer',
  'task-reviewer.toml': 'reviewer',
  'final-reviewer.toml': 'reviewer',
  'security-reviewer.toml': 'reviewer',
}

export function codexModels(packageRoot, configPath) {
  const args = [join(packageRoot, 'skill', 'scripts', 'models.py'), '--install', ...(configPath ? ['--config', configPath] : [])]
  try {
    return JSON.parse(execFileSync('python3', args, { encoding: 'utf8', stdio: 'pipe' })).codex
  } catch (error) {
    throw new Error(error.stderr?.trim() || error.message)
  }
}

export function applyAgentModel(text, { model, effort }) {
  const lines = text.split('\n')
  const at = lines.findIndex((entry) => entry.startsWith('developer_instructions'))
  const head = lines.slice(0, at).filter((entry) => !/^(model|model_reasoning_effort) = /.test(entry))
  const set = [...(model === null ? [] : [`model = "${model}"`]), ...(effort === null ? [] : [`model_reasoning_effort = "${effort}"`])]
  return [...head, ...set, ...lines.slice(at)].join('\n')
}

export function applyAgentModels(kit, roles) {
  if (roles === null) return kit
  const files = kit.files.map((file) => {
    const name = file.path.startsWith('.codex/agents/') ? file.path.slice('.codex/agents/'.length) : null
    return name in AGENT_ROLES ? { ...file, content: applyAgentModel(file.content, roles[AGENT_ROLES[name]]) } : file
  })
  return { ...kit, files }
}
