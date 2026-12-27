"""Run in an offline amd64 Linux container with the extracted release package."""
import http.client
import json
import os
from pathlib import Path
import platform
import runpy
import signal
import subprocess
import sys
import tempfile


def exercise(resources):
    if sys.platform != 'linux' or platform.machine() != 'x86_64':
        raise SystemExit('requires Linux x86_64')
    runtime=resources.resolve()
    assert (runtime/'kernels.tgz').is_file()
    with tempfile.TemporaryDirectory(prefix='natsum-portable-') as temp:
        os.environ.update(HOME=temp, XDG_DATA_HOME=temp, SHELL='/bin/bash',
                          PATH=str(runtime/'bin')+os.pathsep+os.environ['PATH'])
        os.chdir(temp)
        desktop=runpy.run_path(str(runtime/'desktop.py'))
        data=desktop['DATA']
        (data/'desktop.json').write_text(json.dumps({'deeksuckPort':19223,'omlxPort':19224}))
        root=desktop['install_code']()
        assert desktop['install_code']()==root
        print('unpacked',json.loads((root/'backend/natsum-version.json').read_text()),flush=True)
        pty=root/'frontend/gloom-app/node_modules/node-pty'
        assert pty.is_symlink() and pty.resolve()==(root/'backend/natsum-dsh/node_modules/node-pty').resolve()
        subprocess.run([str(runtime/'bin/node'),'--input-type=module','-e',r"""
import assert from 'node:assert/strict';
import {existsSync} from 'node:fs';
import {setTimeout as delay} from 'node:timers/promises';
import {createTerminalService} from './backend/natsum-core/src/upstream-services.mjs';
const terminal=createTerminalService({settingService:{get:async()=>({})}});
try{
 for(let i=0;i<9;i++){
  const {id}=await terminal.create({cols:80,rows:24,cwd:process.env.HOME});
  const output=new Promise((resolve,reject)=>{
   let result='';
   const timeout=setTimeout(()=>reject(Error('terminal did not respond')),15000);
   terminal.onDynamicData(id)(chunk=>{
    result+=chunk;
    const shell=/owner=(\d+),pty=42/.exec(result);
    if(shell&&result.includes('31 91')){clearTimeout(timeout);resolve(shell[1]);}
   });
  });
  await terminal.resize({id,cols:91,rows:31});
  await terminal.write({id,data:"printf 'owner=%s,pty=%s\\n' \"$$\" $((6*7)); stty size\r"});
  const pid=await output;
  await terminal.dispose({id});
  assert.deepEqual(await terminal.listTerminalIdsUnderPath({path:process.env.HOME}),[]);
  // An empty UI list does not guarantee that the shell or master closed.
  for(let n=0;n<150&&existsSync('/proc/'+pid);n++)await delay(20);
  assert(!existsSync('/proc/'+pid),'disposed terminal left its shell running');
 }
 console.log('original Gloom terminal: 9 open/write/resize/read/close cycles, all shells reaped');
}finally{terminal.disposeAll();}
"""],cwd=root,timeout=50,check=True)
        try:
            origin,pid,owned=desktop['start']()
            assert owned
        except Exception:
            if (data/'desktop.log').exists():
                print((data/'desktop.log').read_text()[-1200:])
            raise
        try:
            def request(route,body=None):
                conn=http.client.HTTPConnection('127.0.0.1',5279,timeout=40)
                try:
                    if body is None:
                        conn.request('GET',route)
                    else:
                        conn.request('POST','/natsum-files/v1/'+route,json.dumps(body),
                                     {'Content-Type':'application/json','Origin':origin,'X-Natsum-Intent':'1'})
                    res=conn.getresponse()
                    raw=res.read()
                    assert res.status==200,(route,res.status,raw[:240])
                    return raw if route=='/' else json.loads(raw)
                finally:
                    conn.close()
            assert request('/healthz')['ok']
            assert b'<script' in request('/')
            info=request('workspace/info',{})['value']
            assert Path(info['root']).is_relative_to(temp) and len(info['executors'])==7
            print('packaged desktop health, web entry and kernel readiness',
                  [(x['id'],x['ready']) for x in info['executors']],flush=True)
            services=request('natsum/gloom',{'service':'runtime','method':'describe','args':[]})['value']
            assert 'saveProject' in services['project'] and 'deleteProject' in services['project']
            print('original service catalog',len(services),flush=True)
        finally:
            os.kill(pid,signal.SIGTERM)
            os.waitpid(pid,0)


if __name__=='__main__':
    exercise(Path(sys.argv[1]))
