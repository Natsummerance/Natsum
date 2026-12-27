"""Read the original ZCode reference catalogs without running any model."""
import http.client
import json
import unittest

import test_native_services as fixtures


class ReferenceCatalog(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp
    call = fixtures.NativeServicesTests.call

    def pocket(self, service, method, scope):
        channel = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=20)
        try:
            channel.request('POST', '/v1/natsum/gloom', json.dumps({
                'service': service, 'method': method, 'args': [scope], 'executor': 'zcode',
            }), {'Content-Type': 'application/json', 'Origin': self.server.origin,
                 'X-Natsum-Intent': '1', 'X-Natsum-Client-Mode': 'web-remote-replayable'})
            response = channel.getresponse()
            result = json.loads(response.read())
            self.assertEqual(response.status, 200, result.get('error'))
            return result['value']
        finally:
            channel.close()

    def test_workspace_and_live_reference_producers(self):
        workspace = {'workspacePath': str(self.work)}
        selection = {'providerId': 'oMLX', 'modelId': 'fixture-model'}
        skill = self.work / '.agents/skills/catalog-fixture/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('---\nname: catalog-fixture\ndescription: A disposable reference\n---\nFixture')

        def catalogs(scope):
            # The Gloom picker uses pluginManagement (fixed to ZCode) and
            # agent (the selected executor). Both must use the correct owner.
            plugins = self.call('pluginManagement', 'getPluginReferenceCatalog', scope, executor='auto')
            skills = self.call('agent', 'getSkillReferenceCatalog', scope, executor='auto')
            self.assertIn('catalog-fixture', [item['name'] for item in skills['skills']])
            return plugins, skills

        self.assertEqual([row['authority'] for row in catalogs(workspace)], ['workspace'] * 2)
        for executor in ('pi', 'zcode'):
            with self.subTest(executor=executor):
                sid = 'catalog-' + executor
                scope = {**workspace, 'sessionId': sid}
                self.call('session', 'createSession', {**scope, 'model': selection}, executor=executor)
                native = self.server.native_services
                actors = native._actors(sid)
                actual = catalogs(scope)
                self.assertEqual(native._actors(sid), actors, 'A picker must not create or replace the kernel')
                if executor == 'pi':
                    self.assertEqual([row['authority'] for row in actual], ['workspace'] * 2)
                    self.assertFalse(native._actors(sid, 'zcode'))
                else:
                    actor, = native._actors(sid, 'zcode')
                    wire = {'workspace': {**workspace, 'workspaceKey': str(self.work)},
                            'sessionId': actor.native_session_id}
                    for name, result in zip(('plugins', 'skills'), actual):
                        self.assertEqual(result['authority'], 'session')
                        self.assertEqual(result, actor.request(name + '/referenceCatalog', wire))
                    for service, name in (('pluginManagement', 'Plugin'), ('agent', 'Skill')):
                        value = self.pocket(service, 'get' + name + 'ReferenceCatalog', scope)
                        self.assertEqual(value['authority'], 'workspace')
                    self.assertEqual(native._actors(sid), actors)
        self.assertFalse(self.model.calls)


if __name__ == '__main__':
    unittest.main()
