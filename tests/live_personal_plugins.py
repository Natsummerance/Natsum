"""Opt-in local marketplace proof. No network, no change to the user's plugin stores.

NATSUM_TEST_LIVE_COMMAND=third-party runs the last step with a resident local
model. Input archives are never copied to a report or an application build.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil

# Only packages reviewed for the test are executable. Keep the original directory
# structure and manifest, including the upstream hook and skill instructions.
PACKAGES = {
    'code-review': ('1.0.1', '8a3544adfc3e0ba0da7991697c7be617b9c4b303efbc7b013471e58b43cbc88b'),
    'frontend-design': ('1.1.1', '3c7fbe636de66b461f87a38e4a48d571303f17db3264424f2a12dd1ad7fe4173'),
    'skill-creator': ('a7ba5b93db0c', 'ff76f2af1436838b5fb62ed12296484c7323d30b3f5a81263d2a4851797affa1'),
    'plugin-dev': ('0.1.1', '3e9f6cae764a3ebd70668110a1a5ac870f13def4fbb7f7fd5a4d9763f72f39bb'),
    'commit-commands': ('1.0.1', '138f746f1713c6548c5f6f9f008f2be20e32cb65536f16bc81d7d1530845a90f'),
    'feature-dev': ('1.0.1', 'a05b588238d43f197acf1f916c9496293d034b1f1f4ebfb06d23174d8998531f'),
    'explanatory-output-style': ('1.0.1', 'd72fd1b6fe4b66c93ffe515323081ab5d9f7f6e32d36ff0112a13f74c8423301'),
}
MARKET = 'natsum-acceptance'
KERNELS = ('pi', 'dsh', 'zcode', 'codex', 'claude', 'opencode', 'loop')


def digest(package):
    acc = hashlib.sha256()
    for item in sorted(package.rglob('*')):
        if item.is_symlink():
            raise RuntimeError('symlink in extension')
        if item.is_file() and not item.name.startswith('.in_use'):
            acc.update(item.relative_to(package).as_posix().encode() + b'\0')
            acc.update(hashlib.sha256(item.read_bytes()).digest())
    return acc.hexdigest()


def prepare(root):
    cache = Path.home() / '.claude/plugins/cache/claude-plugins-official'
    manifest = root / '.claude-plugin/marketplace.json'
    manifest.parent.mkdir(parents=True)
    entries = []
    for name, (version, expected) in PACKAGES.items():
        source = cache / name / version
        if source.is_symlink() or digest(source) != expected:
            raise RuntimeError('missing or changed local plugin: ' + name)
        installed = root / 'plugins' / name
        shutil.copytree(source, installed, symlinks=True, ignore=shutil.ignore_patterns('.in_use*'))
        if digest(installed) != expected:
            raise RuntimeError('plugin changed while copying')
        cfg = json.loads((installed / '.claude-plugin/plugin.json').read_text())
        assert cfg['name'] == name
        entries.append(dict(name=name, source='./plugins/' + name, version=cfg.get('version', '1.0.0')))
    manifest.write_text(json.dumps(dict(name=MARKET, owner={'name': 'Local'}, plugins=entries)))


@contextmanager
def enabled(server, post, work):
    data = Path(server.data_root).resolve()
    assert work.resolve().is_relative_to(data) and work.resolve() != data
    source = data / 'personal-source'
    prepare(source)

    def call(method, service='pluginManagement', executor='zcode', **params):
        return post('gloom', dict(service=service, method=method, executor=executor,
                                  args=[dict(workspacePath=str(work), **params)]))

    def skills(executor):
        return {(s.get('pluginName'), s['name']) for s in
                call('getSkillReferenceCatalog', 'agent', executor)['skills'] if s.get('enabled')}

    def commands():
        return {c['name'] for c in call('readWorkspacePresentation', 'session')['slashCommands']}

    def check(enabled):
        for executor in KERNELS:
            assert (('frontend-design', 'frontend-design') in skills(executor)) == enabled, executor
            rows = call('listPlugins', executor=executor)['plugins']
            active = {it['id'] for it in rows if it.get('enabled')}
            assert (('frontend-design@' + MARKET) in active) == enabled, executor

    call('addPluginMarketplace', source=str(source))
    ids = []
    try:
        for name in PACKAGES:
            pid = name + '@' + MARKET
            result = call('installPlugin', pluginName=name, marketplace=MARKET, scope='user')
            ids.append(pid)
            assert len(result['installedPlugins']) == 1, name
            assert call('setPluginEnabled', pluginId=pid, enabled=True, scope='user')['enabled']
        check(True)
        entries = {p['pluginId']: p for p in call('getPluginReferenceCatalog', 'agent')['plugins']}
        assert all(entries[pid]['enabled'] for pid in ids)
        assert 'feature-dev:code-explorer' in entries['feature-dev@' + MARKET]['subagentNames']
        commands_in_market = {'code-review', 'feature-dev', 'commit', 'create-plugin'}
        assert commands_in_market <= commands()
        pid = 'frontend-design@' + MARKET
        assert not call('setPluginEnabled', pluginId=pid, enabled=False, scope='user')['enabled']
        check(False)
        assert call('setPluginEnabled', pluginId=pid, enabled=True, scope='user')['enabled']
        check(True)
        print('local plugins', len(ids), 'seven catalogs, real commands, disabled and restored', flush=True)
        yield call
    finally:
        for pid in reversed(ids):
            call('uninstallPlugin', pluginId=pid, removeCache=True)
        call('removePluginMarketplace', marketplace=MARKET)
    assert not commands_in_market.intersection(commands())
    check(False)
    print('uninstalled, marketplace removed, catalogs cleared', flush=True)


def verify(server, post, work, kernel, send):
    with enabled(server, post, work):
        if kernel != 'zcode':
            raise ValueError('choose zcode to run the native plugin skill')
        result, _ = send('只调用一次 Skill 工具，加载已启用的 frontend-design:frontend-design 插件技能。'
                         '不要设计项目、执行命令、读写文件或联网。只回复该技能正文中紧接标题之后的第一个二级英文标题。')
        tools = result.get('tools', [])
        print('native skill', [(t['name'], t.get('state')) for t in tools], flush=True)
        for tool in tools:
            if tool.get('state') == 'failed':
                print('failed tool', tool['name'], str(tool.get('result', ''))[:200], flush=True)
        assert any('skill' in t['name'].lower() and t.get('state') != 'failed'
                   for t in tools), 'native skill invocation absent'
        assert 'ground your designs in the subject matter' in result['answer'].lower()


def verify_agent(server, post, work, kernel, send, marker, model, sid):
    import time
    from native_projection import SUBAGENT_NAMES
    assert kernel == 'zcode'
    # A plain chat rule must not absorb input requiring a native plugin.
    prefs=server.preferences.call({},server.history)
    rules=[dict(provider=model['provider'],model=model['id'],task=task,executor='pi')
           for task in ('chat','coding','file')]
    server.preferences.call(dict(patch=dict(routeRules=rules),expectedRevision=prefs['revision']),server.history)
    with enabled(server,post,work):
        result,_=send('[@feature-dev](plugin://feature-dev@'+MARKET+') 请只调用一次 Agent 工具，'
            'subagent_type 必须为 feature-dev:code-explorer。子代理任务为仅读取当前项目下的 proof.txt，'
            '只返回其中的八位数字。父代理不能自己读文件，等子代理返回后只回复该数字。'
            '不要使用其他工具、命令、网络，不得修改任何文件。')
        calls=[t for t in result.get('tools',[]) if t['name'] in SUBAGENT_NAMES]
        print('third-party agent',result['executor'],[(t['name'],t.get('state'),(t.get('input') or {}).get('subagent_type'),
              marker in str(t.get('result')),bool(t.get('childSessionId'))) for t in calls],flush=True)
        # Released background children may continue in a separate run.
        for _ in range(70):
            responses=post('runs',dict(op='snapshot',sessionId=sid))['runs']
            if any(marker in (row.get('answer') or '') for row in responses):break
            time.sleep(.5)
        print('team replies',[(row.get('executor'),row.get('state'),len(row.get('answer') or ''),
              marker in (row.get('answer') or '')) for row in responses],flush=True)
        assert result['executor']=='zcode' and any(marker in (row.get('answer') or '') for row in responses)
        assert any(t.get('state')=='succeeded' and 'feature-dev:code-explorer' in json.dumps(t,ensure_ascii=False)
                   for t in calls),'plugin agent did not run'
        assert (work/'proof.txt').read_text()==marker
        print('auto selected native host, plugin child returned correct nonce',flush=True)

