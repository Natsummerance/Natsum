"""Capabilities, freshness and revocation at the common desktop tool boundary."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend/natsum-service"))
import desktop_control as desktop


class DesktopToolTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.controller=desktop.DesktopControls()
        self.addCleanup(self.controller.close)
        self.approval=Mock(return_value={'allow':True})
        self.active=SimpleNamespace(native_owner=SimpleNamespace(data_root=self.root),
            runtime_context=dict(sessionId='local-test',permission='read-only',manualApproval=True),
            computer_control=True,browser_research=False,cancelled=threading.Event(),
            agent=SimpleNamespace(server=SimpleNamespace(approvals=SimpleNamespace(wait=self.approval))))
        self.current=self.active

    def invoke(self,name,**arguments):
        return self.controller.rpc(self.active,name,arguments,lambda:self.current)

    def test_native_preference_can_be_enabled_and_revoked(self):
        for platform in ('win32','darwin'):
            with self.subTest(platform=platform),patch.object(desktop.sys,'platform',platform):
                self.assertFalse(desktop.desktop_enabled(self.active))
                self.assertTrue(desktop.consent(self.root,True))
                self.assertTrue(desktop.desktop_enabled(self.active))
                self.assertFalse(desktop.consent(self.root,False))
                with patch.object(desktop,'perform') as execute:
                    self.assertTrue(self.invoke('computer_elements')['isError'])
                    execute.assert_not_called()
        with patch.object(desktop.sys,'platform','linux'):
            self.assertFalse(desktop.consent(self.root,True))

    def test_bind_actions_to_last_window_snapshot_and_confirm_manual_edits_individually(self):
        def action(active,name,params,current):
            if name=='computer_elements':return dict(elements=[dict(i=2,label='editor',_state='private')])
            self.assertEqual(params['expected'],'private')
            return {'ok':True}
        with patch.object(desktop,'desktop_enabled',return_value=True),patch.object(desktop,'perform',side_effect=action) as execute:
            view=self.invoke('computer_elements',app='A')
            self.assertNotIn('private',json.dumps(view))
            self.approval.assert_not_called()
            self.assertTrue(self.invoke('computer_click_element',app='B',id=2)['isError'])
            self.approval.reset_mock()
            for value in ('本机','π'):
                self.assertNotIn('isError',self.invoke('computer_set_value',app='A',id=2,value=value))
            self.assertEqual(self.approval.call_count,2)
            ids=[args[0][1]['id'] for args in self.approval.call_args_list]
            self.assertEqual(len(set(ids)),2)
            self.active.runtime_context['permission']='workspace-write'
            self.assertNotIn('isError',self.invoke('computer_click_element',app='A',id=2))
            self.assertEqual(self.approval.call_count,2)
            self.invoke('computer_elements',app='B')
            self.assertTrue(self.invoke('computer_click_element',app='A',id=2)['isError'])
            self.assertTrue(self.invoke('computer_click_element',app='B',id=2,expected='forged')['isError'])
            self.assertEqual(execute.call_count,5)

    def test_permission_changed_or_session_cancelled_while_waiting(self):
        with patch.object(desktop,'desktop_enabled',return_value=True),patch.object(desktop,'perform') as execute:
            self.approval.return_value={'allow':False}
            self.assertTrue(self.invoke('computer_type',text='test')['isError'])
            def switch(*_):
                self.current=None
                return {'allow':True}
            self.approval.side_effect=switch
            self.assertTrue(self.invoke('computer_type',text='test')['isError'])
            self.current=self.active
            self.active.cancelled.set()
            self.assertTrue(self.invoke('computer_screenshot')['isError'])
            execute.assert_not_called()

    def test_plan_and_remote_context_cannot_operate_desktop(self):
        def offered():
            return {tool['name'] for tool in desktop.definitions(self.active)}
        self.active.runtime_context.update(permission='workspace-write',planMode=True)
        self.assertIn('computer_elements',offered())
        self.assertNotIn('computer_type',offered())
        self.assertNotIn('browser_snapshot',offered())
        with patch.object(desktop,'desktop_enabled',return_value=True),patch.object(desktop,'perform') as execute:
            self.assertTrue(self.invoke('computer_type',text='test')['isError'])
            self.active.runtime_context['planMode']=False
            self.active.live_plan=True
            self.assertNotIn('computer_click',offered())
            self.active.live_plan=False
            self.assertIn('computer_click',offered())
            self.active.remote_client=True
            self.assertFalse(offered())
            self.assertTrue(self.invoke('computer_elements')['isError'])
            self.assertTrue(self.invoke('computer_screenshot')['isError'])
            execute.assert_not_called()

    def test_switch_off_and_invalid_inputs_never_touch_the_native_process(self):
        with patch.object(desktop,'desktop_enabled',return_value=True),patch.object(desktop,'perform') as execute:
            self.active.computer_control=False
            self.assertTrue(self.invoke('computer_elements')['isError'])
            self.active.computer_control=True
            for args in ({'x':False,'y':3},{'x':float('inf'),'y':3},{'x':1,'y':1,'clickCount':6}):
                self.assertTrue(self.invoke('computer_click',**args)['isError'])
            self.controller.close()
            self.assertTrue(self.invoke('computer_elements')['isError'])
            execute.assert_not_called()
            self.approval.assert_not_called()


if __name__=='__main__':unittest.main()
