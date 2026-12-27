"""Real file checkpoints, CLI event projection and SQLite branch recovery."""
import hashlib
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from uuid import uuid4

from history import History
from native_details import hunks
from native_rewind import apply,plan
from native_turn_commands import reservation,mark_reverted
from omlx import ModelError
from runs import Runs,role_messages


def edit(path,before,after):
    def digest(text):
        return hashlib.sha256(text.encode()).hexdigest() if text is not None else None
    return dict(path=path,before=digest(before),after=digest(after),patches=hunks(before or '',after or ''))


def change(*edits):
    return dict(tools=[dict(id='tool',name='Edit',state='succeeded',input={},summary='edit',
                            observedEdits=list(edits),started=1,ended=2)])


class NativeTurnCommands(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory(prefix='natsum-turn-case-')
        self.addCleanup(folder.cleanup)
        self.dir=Path(folder.name).resolve()
        self.root=self.dir/'project'
        self.root.mkdir()

    def test_exact_reverse_preserves_boundaries_and_permissions(self):
        name='测试.py'
        start='a\r\nb\r\nc'
        middle='x\r\ny\r\nc\r\n'
        end='z\n'
        target=self.root/name
        target.write_bytes(end.encode())
        target.chmod(0o751)
        turns=[change(edit(name,start,middle)),change(edit(name,middle,end))]
        preview,files=plan(self.root,turns)
        self.assertTrue(preview['canApply'],preview)
        self.assertEqual(preview['safeFiles'][0]['operationCount'],2)
        with apply(self.root,files):pass
        self.assertEqual(target.read_bytes(),start.encode())
        self.assertEqual(target.stat().st_mode&0o777,0o751)
        self.assertFalse(plan(self.root,turns)[0]['canApply'])

    def test_created_deleted_and_empty_rollback_if_receipt_fails(self):
        a,b,c=[self.root/name for name in 'abc']
        a.write_text('created');c.write_text('filled')
        turns=[change(edit('a',None,'created'),edit('b','removed',None),edit('c','','filled'))]
        preview,files=plan(self.root,turns)
        self.assertTrue(preview['canApply'],preview)
        with self.assertRaisesRegex(RuntimeError,'journal'):
            with apply(self.root,files):
                self.assertFalse(a.exists());self.assertEqual(b.read_text(),'removed')
                self.assertEqual(c.read_bytes(),b'')
                raise RuntimeError('journal')
        self.assertEqual(a.read_text(),'created');self.assertFalse(b.exists())
        self.assertEqual(c.read_text(),'filled')
        self.assertEqual(set(self.root.iterdir()),{a,c})

    def test_conflict_after_preview_never_overwrites_external_change(self):
        for name in ('a','b'):(self.root/name).write_text('new')
        preview,files=plan(self.root,[change(*[edit(name,'old','new') for name in ('a','b')])])
        self.assertTrue(preview['canApply'])
        (self.root/'b').write_text('external')
        with self.assertRaises(ModelError) as ctx:
            with apply(self.root,files):self.fail('stale preview')
        self.assertEqual(ctx.exception.code,'file_conflict')
        self.assertEqual((self.root/'a').read_text(),'new')
        self.assertEqual((self.root/'b').read_text(),'external')
        self.assertFalse(list(self.root.glob('.natsum-rewind-*')))

    def test_unsafe_or_unproven_checkpoints_are_never_applied(self):
        outside=self.dir/'outside';outside.write_text('end')
        (self.root/'alias').symlink_to(outside)
        (self.root/'dir').symlink_to(self.dir,target_is_directory=True)
        os.link(outside,self.root/'hardlink')
        (self.root/'.git').mkdir();(self.root/'.git/config').write_text('end')
        for name in ('alias','dir/outside','hardlink','../outside','.git/config',str(outside)):
            with self.subTest(name=name):
                preview,files=plan(self.root,[change(edit(name,'start','end'))])
                self.assertFalse(preview['canApply']);self.assertFalse(files)
        item=edit('test','start','end')
        (self.root/'test').write_text('end')
        item['patches'][0]['lines'][0]='-different'
        self.assertEqual(plan(self.root,[change(item)])[0]['unsafeFiles'][0]['reason'],'checkpoint_missing')
        self.assertEqual(outside.read_text(),'end')

    def test_context_only_replays_dialogue(self):
        visible=dict(state='completedSuccess',text='request',answer='output')
        messages=role_messages([dict(visible,compaction={'origin':'auto'}),
                        dict(visible,state='completedInterrupted'),
                        dict(visible,text='/compact keep test',compaction={'origin':'manual'}),
                        dict(visible,text='/trust',controlOnly=True),
                        dict(visible,text='internal actor prompt',workflowStep={'name':'Project task'}),
                        dict(visible,text='no text',answer='')])
        self.assertEqual([m['content'] for m in messages],['request','output','Project task','output','no text'])

    def test_replacement_chain_and_rewind_survive_reopening_history(self):
        workspace=str(self.root)
        path=str(self.dir/'state.sqlite')
        sid=uuid4().hex
        server=SimpleNamespace(workspace=SimpleNamespace(root=workspace))
        def open_runs():
            owner=Runs(server,path)
            self.addCleanup(owner.close)
            return owner
        owner=open_runs()
        start=int(time.time()*1000)
        identifiers=[uuid4().hex for _ in range(3)]
        with reservation(owner,sid,identifiers[0]):
            with self.assertRaises(ModelError):
                with reservation(owner,sid,identifiers[1]):self.fail('overlapping edit')
        for i,ident in enumerate(identifiers):
            turn=dict(id=ident,model='fixture',provider='oMLX',executor='pi',text=str(i),
                      state='running',answer='',reasoning='',started=start+2*i)
            if i:turn.update(replacesTurnId=identifiers[i-1])
            job=owner._call('open',workspace=workspace,guiSessionId=sid,requestId=ident,executor='pi',
                            model={'id':'fixture','provider':'oMLX'},task='chat',turn=turn)
            turn.update(answer='ok',state='completedSuccess',ended=start+2*i+1)
            if i==2:turn.update(change(edit('a','old','new')))
            owner._call('settle',jobId=job['jobId'],state='completed',turn=turn,terminalFrame={'kind':'done'})
        self.assertTrue(owner.close())
        owner=open_runs()
        self.assertEqual(list(owner.rows),identifiers[-1:])
        self.assertEqual(owner._branches[sid],identifiers[-1])
        mark_reverted(owner,sid,[owner.rows[identifiers[-1]]['turn']])
        self.assertTrue(owner.close())
        owner=open_runs()
        self.assertEqual(list(owner.rows),identifiers[-1:])
        self.assertTrue(owner.rows[identifiers[-1]]['turn']['filesReverted'])
        db=History(path,workspace,None)
        self.addCleanup(db.close)
        saved=db.call(dict(op='load',sessionId=sid))['turns']
        self.assertEqual([r['id'] for r in saved],identifiers[-1:])
        self.assertTrue(saved[0]['filesReverted'])

