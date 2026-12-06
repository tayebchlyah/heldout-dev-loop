import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { packageRoot } from './helpers.mjs'

const kitFiles = () => [
  'skill/SKILL.md',
  ...readdirSync(join(packageRoot, 'skills'), { withFileTypes: true }).filter((entry) => entry.isDirectory()).map((entry) => `skills/${entry.name}/SKILL.md`),
  ...readdirSync(join(packageRoot, 'claude/agents')).filter((name) => name.endsWith('.md')).map((name) => `claude/agents/${name}`),
]

const frontmatter = (text) => text.match(/^---\n([\s\S]*?)\n---\n/)?.[1]

test('every kit SKILL.md and Claude agent file has strict YAML frontmatter with a name and a description', async () => {
  const { parse } = await import('yaml').catch(() => assert.fail('yaml package missing: run npm ci && npx playwright install chromium'))
  const files = kitFiles()
  assert.ok(files.includes('skills/release/SKILL.md'))
  for (const file of files) {
    const block = frontmatter(readFileSync(join(packageRoot, file), 'utf8'))
    assert.ok(block, `${file}: no frontmatter block`)
    let data
    assert.doesNotThrow(() => { data = parse(block, { strict: true, uniqueKeys: true }) }, `${file}: frontmatter is not strict YAML`)
    for (const key of ['name', 'description']) {
      assert.equal(typeof data?.[key], 'string', `${file}: ${key} is not a string`)
      assert.ok(data[key].trim(), `${file}: ${key} is empty`)
    }
  }
})
