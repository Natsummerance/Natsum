import {strict as assert} from 'node:assert'
import {mkdtemp, realpath, rm, symlink, writeFile} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'
import {fixedCommands, runWorkflowCommand} from './workflow-run-command.mjs'

async function fixture(t) {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'natsum-workflow-run-')))
  t.after(() => rm(root,{recursive:true,force:true}))
  await writeFile(join(root,'note.txt'),'header\nfirst item\nlast item\n')
  return {root, run:(...args) => runWorkflowCommand(root, args)}
}

test('approved commands run with actual BSD line and byte counting in the selected workspace', async t => {
  const {root,run} = await fixture(t)
  assert.deepEqual(fixedCommands, ['pwd','wc','head','tail'])
  assert.deepEqual(await run('pwd'), {exitCode:0,stdout:root+'\n',stderr:''})
  const count = await run('wc',['-l','note.txt'])
  assert.equal(count.exitCode,0)
  assert.match(count.stdout,/^\s*3 note\.txt\n$/)
  assert.equal((await run('head',['-n','2','--','note.txt'])).stdout,'header\nfirst item\n')
  assert.equal((await run('tail',['-n','1','note.txt'])).stdout,'last item\n')
  assert.deepEqual(await run('head',['-c','4','note.txt']), {exitCode:0,stdout:'head',stderr:''})
  assert.equal((await run('tail',['note.txt'],{output:{tail:5}})).stdout,'item\n')
  assert.deepEqual(await run('wc',['note.txt'],{output:'discard'}), {exitCode:0,stdout:'',stderr:''})
})

test('refuses private files, links, alternate executables and non-read-only flags', async t => {
  const {root,run} = await fixture(t)
  await writeFile(join(root,'.env.qa'),'not published')
  await symlink('note.txt', join(root,'link.txt'))
  for (const args of [
    ['node',['-v']], ['/bin/sh',[]], ['wc',['-l','.env.qa']], ['tail',['link.txt']], ['head',['../note.txt']],
    ['tail',['-f','note.txt']], ['pwd',['--help']], ['wc',['note.txt'],{env:{}}], ['pwd',[],{output:{tail:0}}],
  ]) await assert.rejects(run(...args))
  await assert.rejects(run('head',['note.txt'],{timeoutMs:1}), {name:'TimeoutError'})
  await assert.rejects(runWorkflowCommand(root,['pwd'],AbortSignal.abort()), {name:'AbortError'})
})
