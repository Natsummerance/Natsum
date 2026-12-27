"""Gloom Settings and ZCode app-server review on an owned disposable project."""
import json
import sys
import time
import unittest
from unittest.mock import patch

import test_native_services as fixture


class WorkspaceHookReview(unittest.TestCase):
    setUp = fixture.NativeServicesTests.setUp
    call = fixture.NativeServicesTests.call
    sid = 'owned-review'

    def config(self, project='.zcode'):
        config = self.work/project/'config.json'
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({'hooks': {'enabled':True,'events':{
            'UserPromptSubmit':[{'hooks':[{'type':'process','command':'/usr/bin/true'}]}]}}}))
        return config

    def load(self, sid=None):
        return self.call('hooks', 'loadHooks', dict(workspacePath=str(self.work), sessionId=sid or self.sid, scope='all'))

    def command(self,kind,command_id=None,**payload):
        root = str(self.work)
        envelope = dict(workspace={'workspacePath':root,'workspaceKey':root},sessionId=self.sid,clientId='owned',
                        commandId=command_id or kind,issuedAt=int(time.time()*1000),type=kind,payload=payload)
        params = dict(workspacePath=root,sessionId=self.sid,envelope=envelope,localRow=True)
        return self.call('agent','sendConversationCommandV4',params,executor='pi')

    def target(self, item):
        return {k:item[k] for k in ('sessionId','taskId','runId','workspaceIdentity','bundleDigest',
                                    'reviewFlowId','generation','interactionId')}

    def test_actual_review_toggle_trust_and_revoke_do_not_create_model_sessions(self):
        path = self.config()
        seen = self.load()
        self.assertEqual(seen['workspaceHookAdmission']['pendingCount'],1)
        hook, = seen['hooks']
        target = dict(sessionId=self.sid,workspaceIdentity=str(self.work),bundleDigest=hook['workspaceHook']['bundleDigest'])
        self.assertFalse(self.server.native_services.workspace_reviews.reviews)
        self.assertEqual(self.command('requestWorkspaceHookReview',**target)['status'],'accepted')
        self.assertEqual(self.command('requestWorkspaceHookReview',**target)['status'],'duplicate')
        self.assertEqual(self.load('another-session')['pendingInteractions'],[])
        event, = self.load()['pendingInteractions']
        old = self.target(event['payload'])
        key = event['payload']['items'][0]['reviewItemId']
        self.assertEqual(self.command('toggleWorkspaceHookReviewItem',**old,reviewItemId=key,enabled=False)['status'],'accepted')
        self.assertFalse(json.loads(path.read_text())['hooks']['events']['UserPromptSubmit'][0]['hooks'][0]['enabled'])
        decision = {'action':'trust_selected','reviewItemIds':[key]}
        stale = self.command('respondWorkspaceHookReview','stale',**old,decision=decision)
        self.assertEqual(stale['status'],'failed')
        current = self.load()['pendingInteractions'][0]['payload']
        self.assertGreater(current['generation'],old['generation'])
        self.assertEqual(self.command('respondWorkspaceHookReview',**self.target(current),decision=decision)['status'],'accepted')
        state = self.load()
        self.assertFalse(state['pendingInteractions'])
        hook = state['hooks'][0]
        self.assertFalse(hook['enabled'])
        self.assertEqual(hook['workspaceHook']['trustState'],'trusted_persistent')
        revoke = dict(target,bundleDigest=hook['workspaceHook']['bundleDigest'],
                      hookDeclarationDigests=[hook['workspaceHook']['hookDeclarationDigest']])
        # Reproduce a late Settings refresh racing with the native revoke ACK.
        from unittest.mock import patch
        from workspace_hooks import Review
        send = Review.command
        def late_refresh(review, command):
            result = send(review, command)
            with review.changed:
                review.pending = [event]
            return result
        with patch.object(Review,'command',late_refresh):
            self.assertEqual(self.command('revokeWorkspaceHookTrust',**revoke)['status'],'accepted')
        self.assertFalse(self.load()['pendingInteractions'])
        self.assertEqual(self.load()['hooks'][0]['workspaceHook']['trustState'],'pending_trust')
        self.assertFalse(self.server.native_services.workspace_reviews.reviews)
        self.assertFalse(self.server.native_services.sessions)
        self.assertFalse(self.model.calls)

    def test_disabled_stale_remote_and_legacy_settings_never_gain_authority(self):
        self.assertIsNone(self.load()['workspaceHookAdmission'])
        legacy = self.config('.gloom')
        prior = legacy.read_text()
        self.assertIsNone(self.load()['workspaceHookAdmission'])
        self.assertEqual(legacy.read_text(),prior)
        self.assertFalse((self.work/'.zcode/config.json').exists())
        self.config()
        item = self.load()['hooks'][0]['workspaceHook']
        identity = dict(sessionId=self.sid,workspaceIdentity=str(self.work),bundleDigest=item['bundleDigest'])
        for field, replacement in [('workspaceIdentity',str(self.work.parent)),('sessionId','other'),('bundleDigest','d'*64),
                                   ('remoteSessionId','unbound')]:
            invalid = {**identity,field:replacement}
            result = self.command('requestWorkspaceHookReview',field,**invalid)
            self.assertEqual(result['reasonCode'],'workspace_hooks_snapshot_mismatch')
        with patch('workspace_hooks.enabled',return_value=False):
            self.assertIsNone(self.load()['workspaceHookAdmission'])
            result = self.command('requestWorkspaceHookReview','disabled',**identity)
            self.assertEqual(result['reasonCode'],'workspace_hooks_blocked_by_policy')
        self.assertFalse(self.server.native_services.workspace_reviews.reviews)
        self.assertEqual(legacy.read_text(),prior)

    def test_settings_pretrust_uses_exact_canonical_path_and_native_store(self):
        self.config()
        item = self.load()['hooks'][0]['workspaceHook']
        grant = dict(workspacePath=str(self.work),workspaceIdentity=str(self.work),
                     bundleDigest=item['bundleDigest'],hookDeclarationDigest=item['hookDeclarationDigest'])
        self.assertFalse(self.call('hooks','grantWorkspaceHookTrust',{**grant,'workspaceIdentity':str(self.work.parent)})['accepted'])
        self.assertTrue(self.call('hooks','grantWorkspaceHookTrust',grant)['accepted'])
        state = self.load()
        self.assertIsNone(state['workspaceHookAdmission'])
        self.assertEqual(state['hooks'][0]['workspaceHook']['trustState'],'trusted_persistent')
        self.assertEqual(self.server.native_services.sessions,{})

    def test_pretrusted_hook_executes_at_the_original_user_prompt(self):
        self.check_pretrusted_hook('workspace-write', expect_file=True)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS native child write boundary')
    def test_hook_trust_does_not_grant_workspace_writes_in_manual_mode(self):
        self.check_pretrusted_hook('read-only', expect_file=False)

    def check_pretrusted_hook(self, permission, *, expect_file):
        models = self.bridge.models()
        self.bridge.models=lambda:[{**item,'name':item['id']} for item in models]
        marker = self.work/'owned-hook-marker'
        path = self.config()
        value = json.loads(path.read_text())
        value['hooks']['events']['UserPromptSubmit'][0]['hooks'][0].update(
            command='/usr/bin/touch', args=[str(marker)])
        path.write_text(json.dumps(value))
        item = self.load()['hooks'][0]['workspaceHook']
        grant = dict(workspacePath=str(self.work),workspaceIdentity=str(self.work),
                     bundleDigest=item['bundleDigest'],hookDeclarationDigest=item['hookDeclarationDigest'])
        self.assertTrue(self.call('hooks','grantWorkspaceHookTrust',grant)['accepted'])
        selection = {'providerId':'oMLX','modelId':'fixture-model'}
        scope = dict(workspacePath=str(self.work),sessionId=self.sid)
        self.call('agent','createSession',{**scope,'model':selection},executor='zcode')
        self.assertFalse(marker.exists())
        self.server.modes.change(dict(op='permission', sessionId=self.sid, value=permission))
        self.call('agent','sendPrompt',{**scope,'content':'Verify the owned hook.',
            'inputId':'owned-hook-input','modelSelection':selection},executor='zcode')
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            rows = self.server.runs.snapshot(self.sid)['runs'] if self.server.runs else []
            if rows and rows[0]['state']!='running':break
            time.sleep(.05)
        run, = rows
        self.assertEqual(run['state'],'completedSuccess')
        self.assertEqual(marker.is_file(), expect_file)
