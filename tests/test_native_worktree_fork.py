"""Original ManagedWorktree -> official native fork; owned fixtures only."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
import test_native_services as fixtures
from native_history import read_history
from native_task_storage import NativeTaskStorage


class NativeWorktreeFork(unittest.TestCase):
    call = fixtures.NativeServicesTests.call

    def setUp(self):
        fixtures.NativeServicesTests.setUp(self)
        models=self.bridge.models
        self.bridge.models=lambda:[{**row,'name':row['id']} for row in models()]

    def test_original_host_git_fork_native_ledger_cwd_resume_and_lifecycle(self):
        def git(*args):
            return subprocess.check_output(['git', '-c', 'user.name=Natsum fixture', '-c',
                'user.email=fixture@example.invalid', *args], cwd=self.work, text=True, stderr=subprocess.STDOUT)
        git('init', '-b', 'main')
        (self.work/'owned.txt').write_text('Original worktree fixture')
        git('add', 'owned.txt');git('commit', '-m', 'Owned worktree fixture')
        projects=self.call('project', 'readProjects')
        project=next(project for project in projects if any(root['rootPath']==str(self.work) for root in project['roots']))
        sid='owned-fork-parent'
        self.call('agent','createSession',{'workspacePath':str(self.work),'sessionId':sid,
            'projectId':project['id'],
            'model':{'providerId':'oMLX','modelId':'fixture-model'},
            'importedHistory':{'source':'claudeCode','title':'Owned fork parent',
                'messages':[{'role':'user','content':'Owned original user','timestamp':1000},
                            {'role':'assistant','content':'Owned original answer','timestamp':2000}]}},executor='zcode')
        self.call('tasks','listTaskMetas',{'workspacePath':str(self.work)},executor='zcode')
        service=self.server.native_services
        source=service.native_conversation_rows(sid)
        row=next(row for row in source['rows'] if row['kind']=='assistantText')
        envelope={'workspace':{'workspacePath':str(self.work),'workspaceKey':str(self.work)},
            'commandId':'owned-fork-command','clientId':'owned-worktree-host','sessionId':sid,
            'issuedAt':int(time.time()*1000),
            'type':'forkAssistant','baseRevision':source['atRevision'],'baseLogEpoch':source['atLogEpoch'],
            'payload':{'target':{'rowId':row['rowId'],**({'entityId':row['entityId']} if row.get('entityId') else {})}}}
        started=self.call('managedWorktree','forkToWorktree',{'workspacePath':str(self.work),'envelope':envelope},executor='zcode')
        self.assertTrue(started['ok'],started)
        deadline=time.monotonic()+25;child=None
        while time.monotonic()<deadline:
            creations=self.call('managedWorktree','listCreations',executor='zcode')
            record=next((record for record in creations if record['id']==started['creationId']),None)
            if record and record['phase']=='failed':self.fail(str(record.get('error')))
            child=next((key for key,value in service.sessions.items() if value.get('parentSessionId')==sid),None)
            if child and record is None:break
            time.sleep(.05)
        self.assertIsNotNone(child,creations)
        descriptor=service.sessions[child];cwd=Path(descriptor['cwd'])
        self.assertNotEqual(cwd,self.work);self.assertEqual((cwd/'owned.txt').read_text(),'Original worktree fixture')
        parent=service.native_snapshot(sid);fork=service.native_snapshot(child)
        self.assertEqual(fork['session']['sessionId'],child)
        self.assertEqual(Path(descriptor['nativeWorkspacePath']),cwd)
        viewed=self.call('session','readSession',{'workspacePath':str(self.work),'sessionId':child},executor='zcode')
        self.assertEqual(viewed['session']['workspace']['workspacePath'],str(self.work))
        original=[message['info']['messageId'] for message in parent['messages']]
        self.assertEqual(fork['session']['parentSessionId'],parent['session']['sessionId'])
        self.assertEqual([message['info']['role'] for message in fork['messages'][:len(original)]],
                         [message['info']['role'] for message in parent['messages']])
        self.assertEqual([[part['text'] for part in message['parts'] if part['type']=='text'] for message in fork['messages'][:len(original)]],
                         [[part['text'] for part in message['parts'] if part['type']=='text'] for message in parent['messages']])
        self.assertEqual(descriptor['nativeProfileOwner'],sid)
        def assert_history_ledger(*,completed=False):
            loaded=read_history(self.server.history,{'op':'load','sessionId':child},service)
            # Canonical Runs can settle before the original native reader has
            # finished its asynchronous rows capture. Wait for that actual
            # cache receipt; do not manufacture an atomic history watermark.
            if completed:
                until=time.monotonic()+5
                while 'owned-worktree-tool' not in loaded['nativeLedger']['coveredRequestIds'] and time.monotonic()<until:
                    time.sleep(.1)
                    loaded=read_history(self.server.history,{'op':'load','sessionId':child},service)
            official=service.native_conversation_rows(child)
            self.assertEqual(loaded['nativeRows'],official['rows'])
            self.assertTrue(all(row.get('rowId') for row in loaded['nativeRows']))
            self.assertIn('Owned original user',json.dumps(loaded['nativeRows']))
            self.assertIn('Owned original answer',json.dumps(loaded['nativeRows']))
            self.assertEqual(loaded['nativeLedger']['kind'],'worktreeFork')
            self.assertNotIn('nativeImport',loaded,'A native fork is not an imported history')
            self.assertNotIn('importedHistorySource',service.sessions[child])
            if completed:
                self.assertIn('owned-worktree-tool',loaded['nativeLedger']['coveredRequestIds'])
                self.assertEqual([turn['id'] for turn in loaded['turns']],['owned-worktree-tool'])
            else:self.assertEqual(loaded['turns'],[])
            listing=read_history(self.server.history,{'op':'list'},service)
            listed=next(item for item in listing['sessions'] if item['id']==child)
            self.assertEqual(listed['nativeLedger']['kind'],'worktreeFork')
            self.assertNotIn('nativeImport',listed)
            return loaded
        assert_history_ledger()
        self.assertEqual(self.model.calls,[],'Forking never submits a model request')
        self.assertEqual(service._command_result({'commandId':envelope['commandId']})['result']['sessionId'],child)
        pool=self.server.native_actors
        with pool.lock:
            parents={id(actor) for key,actor in pool.actors.items() if key[1]==sid}
            children={id(actor) for key,actor in pool.actors.items() if key[1]==child}
        self.assertTrue(parents&children,'Child is an alias of the actual original native store/authority')
        # A cold resumed child still belongs to the original workspace while
        # its native Bash tool executes in the actual new Git worktree.
        self.call('session','closeSession',{'workspacePath':str(self.work),'sessionId':child},executor='zcode')
        resumed=self.call('session','resumeSession',{'workspacePath':str(self.work),'sessionId':child},executor='zcode')
        self.assertEqual(resumed['session']['workspace']['workspacePath'],str(self.work))
        # The default Host permission is read-only. This owned write fixture
        # explicitly authorizes its shell proof through both existing owners.
        self.server.modes.change({'op':'permission','sessionId':child,'value':'danger-full-access'},
            self.server.preferences.call({},self.server.history)['values'])
        self.call('session','setMode',{'workspacePath':str(self.work),'sessionId':child,'mode':'yolo'},executor='zcode')
        phase=[]
        def shell_selector(body):
            names=[tool.get('function',tool).get('name') for tool in body.get('tools',[])]
            arguments={'command':'pwd > child-cwd-proof.txt','description':'Record the owned fixture working directory'}
            if 'bash' in phase:return None
            if 'Bash' in names:
                phase.append('bash');return ('Bash',arguments,None)
            search=next((name for name in ('LocalToolSearch','ToolSearch') if name in names),None)
            if search and not phase:
                phase.append('search');return (search,{'query':'select:Bash'},None)
            if 'DeferredToolCall' in names and phase==['search']:
                phase.append('bash');return ('DeferredToolCall',{'name':'Bash','input':arguments},None)
            return None
        self.model.tool_selector=shell_selector
        self.call('agent','sendPrompt',{'workspacePath':str(self.work),'sessionId':child,
            'content':'Exercise the owned worktree shell fixture','inputId':'owned-worktree-tool',
            'modelSelection':{'providerId':'oMLX','modelId':'fixture-model'}},executor='zcode')
        deadline=time.monotonic()+25
        run=None
        while time.monotonic()<deadline:
            if self.server.runs is None:time.sleep(.05);continue
            snapshot=self.server.runs.snapshot()
            run=next((run for run in snapshot['runs'] if run['requestId']=='owned-worktree-tool'),None)
            if run and run['state']!='running':break
            time.sleep(.05)
        self.assertIsNotNone(run,{'modelCalls':len(self.model.calls)})
        self.assertEqual(run['state'],'completedSuccess',run)
        self.assertTrue(phase and phase[-1]=='bash',{'offered':[
            [tool.get('function',tool).get('name') for tool in body.get('tools',[])] for _,body in self.model.calls]})
        self.assertTrue((cwd/'child-cwd-proof.txt').is_file(),{'tools':run.get('tools')})
        self.assertEqual(Path((cwd/'child-cwd-proof.txt').read_text().strip()).resolve(),cwd)
        self.assertFalse((self.work/'child-cwd-proof.txt').exists())
        with self.subTest('completed-native-ledger-coverage'):
            assert_history_ledger(completed=True)
        self.assertEqual([message['info']['messageId'] for message in service.native_snapshot(sid)['messages']],original)
        # Closing either runtime does not erase the other ledger or worktree.
        self.call('session','closeSession',{'workspacePath':str(self.work),'sessionId':sid},executor='zcode')
        rows=self.call('agent','conversationRowsRangeV4',{'workspacePath':str(self.work),'sessionId':child,'limit':200},executor='zcode')
        self.assertTrue(any(row['kind']=='assistantText' for row in rows['rows']))
        restored=self.call('session','resumeSession',{'workspacePath':str(self.work),'sessionId':sid},executor='zcode')
        self.assertEqual(restored['session']['workspace']['workspacePath'],str(self.work))
        self.assertEqual([message['info']['messageId'] for message in restored['messages']],original)
        self.assertTrue((cwd/'child-cwd-proof.txt').is_file())
        # Use the original public V4 deletion owner, not a profile-directory
        # purge. A fork is not a deletion descendant of its parent.
        parent_task={'workspacePath':str(self.work),'taskId':sid}
        not_archived=self.call('tasks','previewArchivedTaskDeletion',parent_task,executor='zcode')
        self.assertEqual(not_archived.get('blockedReason'),'not-archived')
        archived=self.call('tasks','archiveTask',parent_task,executor='zcode')
        self.assertTrue(archived['archived'])
        def preview_after_settlement(service,method,target):
            # A cold V4 read can still be completing native activation. Await
            # the actual deletion owner's ready revision for either ledger.
            until=time.monotonic()+5
            while True:
                preview=self.call(service,method,target,executor='zcode')
                if preview.get('blockedReason')!='running' or time.monotonic()>=until:return preview
                time.sleep(.1)
        preview=preview_after_settlement('tasks','previewArchivedTaskDeletion',parent_task)
        self.assertNotIn('blockedReason',preview,preview)
        self.assertTrue(any(fork['sessionId']==child for fork in preview['forks']),preview)
        self.assertNotIn(child,preview['sessionIds'])
        batch=self.call('tasks','previewArchivedTaskDeletions',{'tasks':[parent_task]},executor='zcode')
        self.assertEqual(batch['results'][0]['preview']['revision'],preview['revision'])
        deletion_owner=NativeTaskStorage(service)
        scoped_target={'workspace':{'workspacePath':str(self.work)},'sessionId':sid}
        self.assertEqual(deletion_owner.preview(scoped_target),preview)
        self.assertEqual(deletion_owner.preview_many({'items':[scoped_target]})['results'][0]['preview'],preview)
        deleted=self.call('tasks','permanentlyDeleteArchivedTask',{**parent_task,'revision':preview['revision'],'operationId':'owned-delete-parent'},executor='zcode')
        self.assertEqual(deleted['status'],'deleted',deleted)
        self.assertIn(sid,deleted['sessionIds'])
        self.assertNotIn(child,deleted['sessionIds'])
        retried=self.call('tasks','permanentlyDeleteArchivedTask',{**parent_task,'revision':preview['revision'],'operationId':'owned-delete-parent'},executor='zcode')
        self.assertEqual(retried,deleted,'A lost response retries the original deletion receipt')
        self.assertTrue(service.sessions[sid]['nativeDeleted'])
        child_task=self.call('tasks','getTaskMeta',{'workspacePath':str(self.work),'taskId':child},executor='zcode')
        self.assertEqual(child_task['taskId'],child)
        self.assertFalse(child_task.get('deleted',False))
        tasks=self.call('tasks','listTaskMetas',{'workspacePath':str(self.work)},executor='zcode')
        self.assertTrue(any(task['taskId']==child and not task.get('deleted') for task in tasks))
        listed=read_history(self.server.history,{'op':'list'},service)['sessions']
        self.assertTrue(any(item['id']==child for item in listed),'Deleting a parent preserves its fork in Host history')
        child_rows=self.call('agent','conversationRowsRangeV4',{'workspacePath':str(self.work),'sessionId':child,'limit':200},executor='zcode')
        self.assertTrue(child_rows['rows'],'Deleting the parent preserves the native child ledger')
        self.assertTrue((cwd/'child-cwd-proof.txt').is_file())
        child_target={'workspace':{'workspacePath':str(self.work)},'sessionId':child}
        child_preview=preview_after_settlement('agent','previewSessionDeletion',child_target)
        self.assertNotIn('blockedReason',child_preview,child_preview)
        child_deleted=deletion_owner.execute({**child_target,'revision':child_preview['revision'],'operationId':'owned-delete-child'})
        self.assertEqual(child_deleted['status'],'deleted',child_deleted)
        self.assertIsInstance(child_deleted['retainedArtifacts'],int)
        self.assertTrue((self.work/'owned.txt').is_file(),'Session deletion never deletes the source checkout')


if __name__=='__main__':unittest.main()
