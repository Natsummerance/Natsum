import { strict as assert } from 'node:assert'
import { execFile } from 'node:child_process'
import { mkdtemp, mkdir, realpath, writeFile, symlink, link, unlink, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { test } from 'node:test'
import { promisify } from 'node:util'
import { readWorkspace } from './workspace-io.mjs'
import { parseGitLog } from './workspace-io-git.mjs'

const run = promisify(execFile)
const windows=process.platform==='win32'

async function fixture(t) {
  const path = await realpath(await mkdtemp(join(tmpdir(), 'natsum-workflow-test-')))
  t.after(() => rm(path, { recursive: true, force: true }))
  const root = join(path, '工作区 workspace')
  await mkdir(root)
  return { root, path, call: (op, ...args) => readWorkspace(root, op, args) }
}

test('files facade returns UTF-8, sorted brace globs, regex line numbers and binary artifacts', async t => {
  const { root, call } = await fixture(t)
  await mkdir(join(root, 'src'))
  await writeFile(join(root, 'src', 'a.ts'), 'first\n文123\n')
  await writeFile(join(root, 'b.tsx'), '词45\n')
  await writeFile(join(root, 'omit.ts'), '词12\n')
  await writeFile(join(root, '.gitignore'), 'omit.ts\n')
  const bytes = Buffer.from([37, 80, 68, 70, 0, 254])
  await writeFile(join(root, 'diagram.pdf'), bytes)
  assert.equal(await call('read', join(root, 'src', 'a.ts')), 'first\n文123\n')
  assert.deepEqual(await call('glob', '**/*.{ts,tsx}'), ['b.tsx', 'src/a.ts'])
  assert.deepEqual(await call('grep', '\\p{Han}\\d+', '**/*.{ts,tsx}'), [
    { path: 'b.tsx', line: 1, text: '词45' }, { path: 'src/a.ts', line: 2, text: '文123' }
  ])
  assert.deepEqual(await call('artifact-file', 'diagram.pdf'), { base64: bytes.toString('base64'), contentType: 'application/pdf' })
  await assert.rejects(call('read', 'diagram.pdf'))
  await assert.rejects(call('grep', '(', '*.nothing'))
})

test('workspace path boundary, private files, links, inline limit and aborts', async t => {
  const { root, path, call } = await fixture(t)
  const outside = join(path, 'outside.txt')
  await writeFile(outside, 'test fixture only')
  if(windows) {
    const sub=join(path,'outside')
    await mkdir(sub)
    await writeFile(join(sub,'file'),'test fixture only')
    await symlink(sub,join(root,'linked'),'junction')
    for(const denied of ['linked/file','..\\outside.txt','report.pdf:hidden','C:outside.txt','\\\\server\\share\\x'])
      await assert.rejects(call('read',denied))
  } else await symlink(outside, join(root, 'link.txt'))
  await link(outside, join(root, 'hard.txt'))
  await writeFile(join(root, '.env.qa'), 'local fixture')
  await writeFile(join(root, 'report.pdf'), Buffer.alloc(1024 * 1024 + 1))
  for (const denied of ['link.txt', 'hard.txt', '../outside.txt', outside, '.env.qa']) {
    await assert.rejects(call('artifact-file', denied))
  }
  assert.deepEqual(await call('glob', '**/*'), ['report.pdf'])
  await assert.rejects(call('artifact-file', 'report.pdf'), /1 MiB/)
  await assert.rejects(call('write', 'path', 'data'))
  const controller = new AbortController()
  const pending = readWorkspace(root, 'glob', ['**/*'], controller.signal)
  controller.abort()
  await assert.rejects(pending, { name: 'AbortError' })
  await assert.rejects(readWorkspace(root, 'read', ['x'], controller.signal), { name: 'AbortError' })
})

test('read-only Git facade returns real staged, unstaged and untracked state in an unborn repository', async t => {
  const { root, path, call } = await fixture(t)
  await assert.rejects(call('git-status'))
  const git = (...args) => run(process.env.NATSUM_GIT||'git', args, {
    cwd: root, windowsHide:true, env: { HOME:path,PATH:process.env.PATH,GIT_CONFIG_NOSYSTEM:'1',GIT_CONFIG_GLOBAL:join(path,'empty.config'),
      ...(windows?{SystemRoot:process.env.SystemRoot,TEMP:path,TMP:path,USERPROFILE:path}:{}) }
  })
  await git('init', '-q', '--template=', '-b', 'main')
  await writeFile(join(root, 'note with space.txt'), 'before\n')
  await writeFile(join(root, 'delete-me.txt'), 'created then removed\n')
  await writeFile(join(root, '.env.qa'), 'DO_NOT_PUBLISH\n')
  if(!windows) await symlink('../outside', join(root, 'linked'))
  await git('add', '--', 'note with space.txt', 'delete-me.txt', '.env.qa', ...(windows?[]:['linked']))
  await writeFile(join(root, 'note with space.txt'), 'updated contents\n')
  await unlink(join(root, 'delete-me.txt'))
  await writeFile(join(root, 'new.txt'), 'untracked\n')
  const status = await call('git-status')
  assert.deepEqual(status, { branch: 'main', clean: false, staged: ['delete-me.txt', 'note with space.txt'],
    unstaged: ['delete-me.txt', 'note with space.txt'], untracked: ['new.txt'] })
  assert.deepEqual(await call('git-changed-files'), ['new.txt', 'note with space.txt'])
  const diff = await call('git-diff')
  assert.match(diff, /\+updated contents/)
  assert.doesNotMatch(diff, /DO_NOT_PUBLISH|\.env\.qa|\/linked|outside/)
  assert.equal(await call('git-diff', null, 'note with space.txt'), diff)
  await assert.rejects(call('git-diff', null, '.env.qa'))
  await assert.rejects(call('git-diff', '--config'))
  assert.deepEqual(await call('git-log'), [])
  await assert.rejects(call('git-log', 101))
  assert.deepEqual(parseGitLog(['a'.repeat(40), 'Fixture history', 'Natsum', '2026-01-01T12:00:00Z'].join('\0')),
    [{ hash: 'a'.repeat(40), subject: 'Fixture history', author: 'Natsum', date: '2026-01-01T12:00:00Z' }])
})
