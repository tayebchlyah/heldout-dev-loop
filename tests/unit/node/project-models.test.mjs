import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { git, init, initFails, packageRoot, readJson, setup, upgrade } from './helpers.mjs'
import { compareManifest } from '../../../lib/manifest.mjs'
import { AGENT_ROLES, applyAgentModel } from '../../../lib/models.mjs'

const kitCodex = readJson(join(packageRoot, 'skill', 'models.json')).codex
const agent = (repo, name) => readFileSync(join(repo, '.codex', 'agents', name), 'utf8')
const line = (text, key) => new RegExp(`^${key} = "([^"]*)"$`, 'm').exec(text)?.[1] ?? null
const REVIEWERS = ['task-reviewer.toml', 'final-reviewer.toml', 'security-reviewer.toml']

function codexProject(models) {
  const { home, repo } = setup()
  init(repo, home, ['--yes', '--harness=codex'])
  git(repo, 'add', '-A')
  git(repo, 'commit', '-q', '-m', 'init')
  if (models !== undefined) {
    const path = join(repo, 'dev-loop.json')
    writeFileSync(path, `${JSON.stringify({ ...readJson(path), models }, null, 2)}\n`)
  }
  return { home, repo }
}

function failsNamingModels(fn) {
  assert.throws(fn, (error) => {
    assert.equal(error.status, 1)
    assert.match(error.stderr, /models/)
    return true
  })
}

test('codex agent sources hold the kit values, and applyAgentModel round trips them', () => {
  for (const [name, role] of Object.entries(AGENT_ROLES)) {
    const text = readFileSync(join(packageRoot, 'codex', 'agents', name), 'utf8')
    assert.equal(line(text, 'model'), kitCodex[role].model, name)
    assert.equal(line(text, 'model_reasoning_effort'), kitCodex[role].effort, name)
    assert.equal(applyAgentModel(text, kitCodex[role]), text, name)
  }
  const text = 'name = "x"\nmodel = "a"\nmodel_reasoning_effort = "low"\ndeveloper_instructions = """\nmodel = "x"\n"""\n'
  assert.equal(applyAgentModel(text, { model: null, effort: 'high' }),
    'name = "x"\nmodel_reasoning_effort = "high"\ndeveloper_instructions = """\nmodel = "x"\n"""\n')
})

test('init codex writes the default models', () => {
  const { repo } = codexProject()
  for (const [name, role] of Object.entries(AGENT_ROLES)) {
    assert.equal(line(agent(repo, name), 'model'), 'gpt-6.2-sol', name)
    assert.equal(line(agent(repo, name), 'model_reasoning_effort'), kitCodex[role].effort, name)
  }
})

test('init refuses a bad models value before the exists refusal, and keeps that refusal without models', () => {
  const { home, repo } = setup()
  writeFileSync(join(repo, 'dev-loop.json'), JSON.stringify({ models: { codex: { reviewer: { effort: 'huge' } } } }))
  failsNamingModels(() => init(repo, home, ['--yes', '--harness=codex']))
  assert.equal(existsSync(join(repo, '.codex')), false)
  writeFileSync(join(repo, 'dev-loop.json'), JSON.stringify({ version: '1.0.0' }))
  initFails(repo, home, ['--yes', '--harness=codex'], /dev-loop\.json already exists: run upgrade instead/)
})

test('upgrade at the same version writes the project models, null drops a line, local is ignored', () => {
  const { home, repo } = codexProject({ codex: { reviewer: { model: 'gpt-6.3-astra', effort: 'medium' }, planner: { model: null } } })
  const before = Object.fromEntries(['implementer.toml', 'spec-tester.toml'].map((name) => [name, agent(repo, name)]))
  writeFileSync(join(repo, 'dev-loop.local.json'), JSON.stringify({ models: { codex: { implementer: { effort: 'low' } } } }))
  upgrade(repo, home)
  for (const name of REVIEWERS) {
    assert.equal(line(agent(repo, name), 'model'), 'gpt-6.3-astra', name)
    assert.equal(line(agent(repo, name), 'model_reasoning_effort'), 'medium', name)
  }
  assert.equal(line(agent(repo, 'planner.toml'), 'model'), null)
  assert.equal(line(agent(repo, 'planner.toml'), 'model_reasoning_effort'), 'high')
  for (const [name, text] of Object.entries(before)) assert.equal(agent(repo, name), text, name)
  assert.deepEqual(compareManifest(repo, readJson(join(repo, '.dev-loop/MANIFEST.json'))), { changed: [], missing: [] })
  assert.match(upgrade(repo, home), /^0 changed/m)
})

test('upgrade refuses a bad models value, dry run too, and writes nothing', () => {
  const { home, repo } = codexProject({ codex: { reviewer: { effort: 'huge' } } })
  git(repo, 'add', '-A')
  git(repo, 'commit', '-q', '-m', 'bad models')
  failsNamingModels(() => upgrade(repo, home))
  failsNamingModels(() => upgrade(repo, home, ['--dry-run']))
  assert.equal(git(repo, 'status', '--porcelain'), '')
})
