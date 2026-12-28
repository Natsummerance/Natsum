"""Act only on a dedicated test window. No screenshots or global input."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
from uuid import uuid4

def exercise(server_root, target, field, button, verify):
    sys.path.insert(0, str(server_root))
    from desktop_control import consent, TOOLS
    from kernel_mcp import NativeMcp
    from service import computer_permission_status
    status=computer_permission_status()
    assert status.get('platform')==sys.platform,status
    with tempfile.TemporaryDirectory(prefix='natsum-computer-') as home:
        request=SimpleNamespace(native_owner=SimpleNamespace(data_root=home),computer_control=True,
            cancelled=threading.Event(),runtime_context={'permission':'workspace-write','sessionId':uuid4().hex})
        mcp=NativeMcp(None,request)
        def action(name,fail=False,**kwargs):
            response=mcp.rpc({'jsonrpc':'2.0','id':1,'method':'tools/call',
                'params':{'name':name,'arguments':dict(app=target,**kwargs)}})['result']
            if fail:
                assert response.get('isError')
                return
            assert not response.get('isError'), response['content'][0]['text']
            assert '_state' not in str(response) and 'NEVER_OUTPUT_017' not in str(response)
            return json.loads(response['content'][0]['text'])
        def find(ident):
            elements=action('computer_elements')['elements']
            matches=[row['i'] for row in elements if row.get('identifier')==ident or row.get('title')==ident]
            assert len(matches)==1, (ident,[(row.get('identifier'), row.get('role')) for row in elements])
            return matches[0]
        assert not consent(home)
        action('computer_elements',fail=True)
        assert consent(home, True)
        try:
            offered=mcp.rpc(dict(jsonrpc='2.0',id=1,method='tools/list'))['result']['tools']
            assert {name for name in TOOLS if name.startswith('computer_')} <= {t['name'] for t in offered}
            action('computer_set_value',id=0,value='ignored',fail=True)
            index=find(field)
            request.remote_client=True
            action('computer_set_value',id=index,value='ignored',fail=True)
            request.remote_client=False
            request.runtime_context['planMode']=True
            action('computer_set_value',id=index,value='ignored',fail=True)
            request.runtime_context['planMode']=False
            action('computer_set_value',id=index,value='本地索引 π')
            action('computer_click_element',id=find(button))
            verify()
            assert not consent(home,False)
            action('computer_elements',fail=True)
        finally:
            mcp.desktop.close()
    print('Native computer controls passed',sys.platform,flush=True)

def mac(binary,fixture):
    import select
    assert sys.platform=='darwin' and fixture.name=='NatsumOwnedControl'
    os.environ['NATSUM_MAC_CONTROL']=str(binary.resolve(strict=True))
    window=subprocess.Popen([str(fixture)],stdout=subprocess.PIPE)
    try:
        def receive(expected):
            assert select.select([window.stdout],[],[],6)[0],'No window response'
            assert window.stdout.readline().strip()==expected
        receive(b'ready')
        threading.Event().wait(.55)
        exercise(Path(__file__).resolve().parents[1]/'backend/natsum-service',fixture.name,
                 'owned-field','owned-submit',lambda:receive(b'passed'))
    finally:
        if window.poll() is None:window.terminate()
        window.wait(timeout=6)
        window.stdout.close()

if __name__=='__main__' and sys.platform=='darwin':
    mac(Path(sys.argv[1]),Path(sys.argv[2]))


def windows(code):
    import ctypes as c
    from ctypes import wintypes as w
    import queue
    assert sys.platform=='win32' and os.getenv('GITHUB_ACTIONS')=='true'
    u=c.WinDLL('user32',use_last_error=True)
    wnd=c.c_void_p
    atom=c.c_int
    def api(proc,ret,*args):
        proc.argtypes,proc.restype=args,ret
        return proc
    create=api(u.CreateWindowExW,wnd,w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,
               atom,atom,atom,atom,wnd,wnd,wnd,wnd)
    label='Natsum-Owned-'+uuid4().hex
    if hasattr(u,'SetProcessDpiAwarenessContext'):
        api(u.SetProcessDpiAwarenessContext,w.BOOL,wnd)(wnd(-4))
    result=queue.Queue()
    done=threading.Event()
    def window():
        parent=None
        try:
            parent=create(0,'STATIC',label,0x10cf0000,18,20,420,205,None,None,None,None)
            assert parent, c.WinError()
            edit=create(0x200,'EDIT','',0x50010080,16,16,270,30,parent,101,None,None)
            secret=create(0,'EDIT','NEVER_OUTPUT_017',0x50010020,16,58,200,28,parent,102,None,None)
            button=create(0,'BUTTON','Submit',0x50010003,16,110,135,30,parent,103,None,None)
            assert edit and secret and button,c.WinError()
            result.put((edit,button))
            message=w.MSG()
            peek=api(u.PeekMessageW,w.BOOL,c.POINTER(w.MSG),wnd,w.UINT,w.UINT,w.UINT)
            while not done.wait(.005):
                while peek(c.byref(message),None,0,0,1):
                    u.TranslateMessage(c.byref(message))
                    u.DispatchMessageW(c.byref(message))
        except BaseException as e:
            result.put(e)
        finally:
            if parent:api(u.DestroyWindow,w.BOOL,wnd)(parent)
    thread=threading.Thread(target=window,daemon=True)
    thread.start()
    try:
        value=result.get(timeout=6)
        if isinstance(value,BaseException):raise value
        edit,button=value
        def verify():
            text=c.create_unicode_buffer(128)
            get=api(u.GetWindowTextW,atom,wnd,w.LPWSTR,atom)
            send=api(u.SendMessageW,c.c_ssize_t,wnd,w.UINT,w.WPARAM,w.LPARAM)
            for _ in range(80):
                get(edit,text,len(text))
                if text.value=='本地索引 π' and send(button,0xf0,0,0)==1:return
                done.wait(.05)
            raise AssertionError('Native field or button did not receive input')
        exercise(code/'backend/natsum-service',label,'101','Submit',verify)
    finally:
        done.set()
        thread.join(timeout=4)

if __name__=='__main__' and sys.platform=='win32':
    windows(Path(sys.argv[1]))
