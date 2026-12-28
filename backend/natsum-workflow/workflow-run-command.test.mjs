import {strict as assert} from 'node:assert'
import {link, mkdtemp, realpath, rm, symlink, writeFile} from 'node:fs/promises'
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

test('approved commands return line and byte counts from the selected workspace', async t => {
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
  await writeFile(join(root,'备注.txt'),'中文 A\n第二行')
  assert.equal((await run('tail',['-n','1','备注.txt'])).stdout,'第二行')
  assert.match((await run('wc',['-lwm','备注.txt'])).stdout,/^\s*1\s+3\s+8 备注\.txt\n$/)
  assert.match((await run('wc',['-c','备注.txt'])).stdout,/^\s*18 备注\.txt\n$/)
  assert.equal((await run('head',['-c','0','备注.txt'])).stdout,'')
})

test('refuses private files, links, alternate executables and non-read-only flags', async t => {
  const {root,run} = await fixture(t)
  await writeFile(join(root,'.env.qa'),'not published')
  if(process.platform==='win32') {
    await writeFile(join(root,'target.txt'),'sample')
    await link(join(root,'target.txt'),join(root,'link.txt'))
  } else await symlink('note.txt', join(root,'link.txt'))
  for (const args of [
    ['node',['-v']], ['/bin/sh',[]], ['wc',['-l','.env.qa']], ['tail',['link.txt']], ['head',['../note.txt']],
    ['tail',['-f','note.txt']], ['pwd',['--help']], ['wc',['note.txt'],{env:{}}], ['pwd',[],{output:{tail:0}}],
  ]) await assert.rejects(run(...args))
  await assert.rejects(run('head',['note.txt'],{timeoutMs:1}), {name:'TimeoutError'})
  await assert.rejects(runWorkflowCommand(root,['pwd'],AbortSignal.abort()), {name:'AbortError'})
})
