"""Opt-in AppControl acceptance on the temporary owner of native-live-resume."""
import json
import os
from pathlib import Path
import subprocess
import time


def run_host(server, work, model, prompt, followup, *, held=False):
    root = Path(__file__).resolve().parents[1]
    owner = {'workspace': str(work), 'profile': server.data_root, 'ownerPid': os.getpid(),
             'capability': server.internal_capability, 'origin': server.origin}
    data = dict(owner=owner, model=model, prompt=prompt, followup=followup, held=held)
    process = subprocess.run(['node', 'tests/native-app-input-host.mjs'], cwd=root, input=json.dumps(data),
                             text=True, capture_output=True, timeout=55,
                             env={'PATH': os.environ['PATH'], 'HOME': str(work)})
    if process.returncode:
        raise AssertionError(process.stderr[-1600:])
    return json.loads(process.stdout)


def exercise(server, post, kernel, model, work, marker):
    from native import installed
    from preferences import TASKS
    assert installed(kernel) and model['provider'] == 'oMLX' and model['loaded']
    # Route only this temporary owner's fixture. Do not change desktop routing.
    config = post('settings', {})
    rules = [dict(provider=model['provider'], model=model['id'], task=task, executor=kernel)
             for task in TASKS]
    post('settings', dict(expectedRevision=config['revision'], patch={'routeRules': rules}))
    name = model['provider'] + '/' + model['id']
    if model.get('defaultEffort'):
        name += '$' + model['defaultEffort']
    request = run_host(server, work, name, f'请记住这串数字 {marker}，只回复这串数字。不要使用工具。',
                       '请复述我上一条消息要求记住的八位数字。只回复数字，不使用工具。')
    sid = request['session']
    owner = server.native_services
    assert owner.sessions[sid]['executor'] == kernel
    assert owner.sessions[sid]['projectId'] == request['project']
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        state = post('runs', dict(op='snapshot', sessionId=sid, watch=True))
        assert not state['pendingApprovals'] and not state['pendingQuestions']
        if len(state['runs']) == 2 and all(row['state'] != 'running' for row in state['runs']):
            break
        time.sleep(.25)
    else:
        raise AssertionError('AppControl did not settle')
    turns = post('history', dict(op='load', sessionId=sid))['turns']
    assert [turn['id'] for turn in turns] == request['ids']
    assert all(t['state'] == 'completedSuccess' and marker in t['answer'] for t in turns)
    sources = [dict(kind='extension', pluginId=p + '@fixture') for p in ('first', 'second')]
    assert [turn['source'] for turn in turns] == sources
    rows = owner.projection.conversation_snapshot(sid, owner.epoch)['rows']['window']
    assert [row['source'] for row in rows if row['kind'] == 'userInput'] == sources
    assert server.runs.queue_state(sid)['items'] == []
    print('AppControl verified', kernel, request['delivery'], 'two turns, original source rows and idempotent retries')
