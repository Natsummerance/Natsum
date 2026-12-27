"""Account ownership and explicit remote lifecycle, without external connections."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from omlx import ModelError
from remote import RemoteBinding


class RemoteBindingTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-remote-binding-');self.addCleanup(self.temp.cleanup)
        self.account=SimpleNamespace(_get=lambda token: {'user':{'id':1 if token=='one' else 2,'username':'fixture-'+token},'site_cookie':'fixture-site','csrf':'fixture-csrf'} if token in ('one','two') else None)
        self.binding=RemoteBinding(SimpleNamespace(data_root=Path(self.temp.name),server_port=5198))

    def test_same_owner_only_and_secret_is_not_in_status(self):
        self.binding.owner={'id':1,'username':'fixture-one'}
        self.binding.token='one'
        self.binding.info.update(enabled=True,online=True,deviceId='fixture-device')
        self.binding.account=self.account
        self.binding.registration=(self.account,self.account._get('one'), {'auth':'fixture-device:fixture-secret'})
        self.assertEqual(self.binding.authorize('fixture-device:fixture-secret'),'one')
        self.assertIsNone(self.binding.authorize('fixture-device:wrong'))
        self.assertNotIn('fixture-secret',str(self.binding.state(self.account,'one')))
        other=self.binding.state(self.account,'two')
        self.assertNotIn('owner',other);self.assertNotIn('deviceId',other)
        with self.assertRaises(ModelError):self.binding.call({'op':'disable'},self.account,'two')
        self.binding.token='two'
        self.assertIsNone(self.binding.authorize('fixture-device:fixture-secret'))
        self.binding.owner={'id':2,'username':'fixture-two'}
        self.assertIsNone(self.binding.authorize('fixture-device:fixture-secret'))

    def test_manual_disable_survives_selection_and_logout_releases_owner(self):
        with patch.object(self.binding,'_connect') as connect:
            self.binding.call({'op':'selection','provider':'DeekSuck','model':'fixture'},self.account,'one')
            self.assertTrue(self.binding.info['enabled'])
            self.binding.call({'op':'disable'},self.account,'one')
            self.binding.call({'op':'selection','provider':'DeekSuck','model':'fixture'},self.account,'one')
            self.assertFalse(self.binding.info['enabled'])
            self.binding.call({'op':'enable','provider':'DeekSuck','model':'fixture'},self.account,'one')
            self.assertTrue(self.binding.info['enabled'])
            self.binding.logout('one')
            self.assertIsNone(self.binding.owner)
            self.binding.call({'op':'selection','provider':'DeekSuck','model':'fixture'},self.account,'two')
            self.assertEqual(self.binding.owner['id'],2)

    def test_local_admin_uses_site_mount_without_registering_another_device(self):
        row={'user':{'id':1,'role':'admin','username':'local'},'site_cookie':'fixture'}
        account=SimpleNamespace(_get=lambda token:row,origin=lambda:'http://127.0.0.1:8800',
             _request=lambda *a,**k:({'desktop':'reachable'},None))
        self.binding.server.server_port=5279
        result=self.binding.call({'op':'status'},account,'one')
        self.assertTrue(result['online'])
        self.assertEqual(result['pocketUrl'],'/natsum/')
        self.assertIsNone(self.binding.process)

    def test_unrelated_window_does_not_detach_bound_owner(self):
        self.binding.owner={'id':1,'username':'fixture-one'}
        self.binding.token='one'
        self.binding.info.update(enabled=True,online=True)
        self.binding.call({'op':'selection','provider':'oMLX'},self.account,None)
        self.assertTrue(self.binding.info['online'])
        self.binding.call({'op':'selection','provider':'oMLX'},self.account,'one')
        self.assertFalse(self.binding.info['enabled'])

    def test_expiry_is_checked_against_the_binding_not_the_foreground_window(self):
        self.binding.owner={'id':1}
        self.binding.token='one'
        self.binding.account=self.account
        self.binding.info.update(enabled=True,online=True)
        row=self.account._get('one')
        self.binding.registration=(self.account,row,{'deviceId':'temporary','auth':'scoped'})
        self.binding.server.account_token=None
        with patch.object(self.account,'_request',create=True) as revoke:
            self.binding.stop(revoke=True,if_expired=True)
            self.assertEqual(self.binding.authorize('scoped'),'one')
            self.assertTrue(self.binding.info['online'])
            revoke.assert_not_called()
            self.binding.server.account_token='two'
            self.account._get=lambda token:None if token=='one' else {'user':{'id':2}}
            self.binding.stop(revoke=True,if_expired=True)
            self.assertFalse(self.binding.info['online'])
            self.assertIsNone(self.binding.authorize('scoped'))
            self.binding.stop(revoke=True,if_expired=True)
            revoke.assert_called_once_with('POST','/api/harness/devices/temporary/disable',{},
                                          site_cookie=row['site_cookie'],csrf=row['csrf'])

    def test_install_identity_is_stable_private_and_not_machine_serial(self):
        first=self.binding._install_id()
        self.assertEqual(first,self.binding._install_id())
        file=Path(self.temp.name)/'remote/install-id'
        self.assertEqual(file.stat().st_mode&0o777,0o600)
        self.assertGreaterEqual(len(first),24)
