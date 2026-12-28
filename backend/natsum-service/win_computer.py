"""Win10+ native Computer Use. One short-lived, unelevated worker per action.

COM order/IDs follow Microsoft's UIAutomationClient.h at win32metadata
0a23c13af1db90043d98f5824f42802332ff113e. The main process applies consent,
session, mode and cancellation checks before invoking this worker.
"""
import base64
import ctypes as c
from ctypes import wintypes as w
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import struct
import sys
import time
import uuid
import zlib

P, I, U = c.c_void_p, c.c_int, c.c_uint
PTR = c.POINTER
user = c.WinDLL('user32', use_last_error=True)
gdi = c.WinDLL('gdi32', use_last_error=True)
kernel = c.WinDLL('kernel32', use_last_error=True)
ole = c.OleDLL('ole32')
automation = c.WinDLL('oleaut32')


def api(dll, name, result, *arguments):
    proc = getattr(dll, name)
    proc.argtypes, proc.restype = arguments, result
    return proc


def metrics():
    get = api(user, 'GetSystemMetrics', I, I)
    width, height = get(0), get(1)
    if not (0 < width <= 32768 and 0 < height <= 32768 and width*height <= 70_000_000):
        raise ValueError('没有可用的本地显示器')
    return width, height


def screenshot():
    width, height = metrics()
    dc = api(user,'GetDC',P,P)(None)
    mem = api(gdi,'CreateCompatibleDC',P,P)(dc)
    bitmap = api(gdi,'CreateCompatibleBitmap',P,P,I,I)(dc,width,height)
    select = api(gdi,'SelectObject',P,P,P)
    try:
        if not dc or not mem or not bitmap:
            raise ValueError('当前桌面无法截屏')
        original = select(mem,bitmap)
        try:
            if not api(gdi,'BitBlt',I,P,I,I,I,I,P,I,I,U)(mem,0,0,width,height,dc,0,0,0x40CC0020):
                raise ValueError('截屏失败')
        finally:
            select(mem,original)
        # Top-down BGR with DWORD-aligned rows. Emit RGB PNG in memory.
        stride = (3*width+3)&~3
        pixels = bytearray(stride*height)
        array = (c.c_ubyte*len(pixels)).from_buffer(pixels)
        info = c.create_string_buffer(struct.pack('<IiiHH6I',40,width,-height,1,24,0,0,0,0,0,0))
        if api(gdi,'GetDIBits',I,P,P,U,U,P,P,U)(dc,bitmap,0,height,array,info,0)!=height:
            raise ValueError('读取屏幕失败')
    finally:
        if bitmap: api(gdi,'DeleteObject',I,P)(bitmap)
        if mem: api(gdi,'DeleteDC',I,P)(mem)
        if dc: api(user,'ReleaseDC',I,P,P)(None,dc)
    def chunk(name, data):
        return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data))
    rows = bytearray((width*3+1)*height)
    for i in range(height):
        a, b = i*stride, i*(3*width+1)+1
        for j in range(3):
            rows[b+j:b+width*3:3] = pixels[a+2-j:a+width*3:3]
    png = (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))+
           chunk(b'IDAT',zlib.compress(rows,3))+chunk(b'IEND',b''))
    return dict(image=base64.b64encode(png).decode('ascii'),pixelSize=dict(width=width,height=height),scale=1)


class Mouse(c.Structure):
    _fields_ = [('x',I),('y',I),('data',U),('flags',U),('time',U),('extra',P)]


class Key(c.Structure):
    _fields_ = [('code',w.WORD),('scan',w.WORD),('flags',U),('time',U),('extra',P)]


class Native(c.Union):
    _fields_ = [('mouse',Mouse),('key',Key)]


class Input(c.Structure):
    _fields_ = [('kind',U),('event',Native)]


def send(events):
    stream = (Input*len(events))(*events)
    if api(user,'SendInput',U,U,P,I)(len(stream),stream,c.sizeof(Input)) != len(stream):
        raise ValueError('当前窗口不允许输入')


def mouse(flags, data=0):
    return Input(0,Native(mouse=Mouse(0,0,data,flags,0,None)))


def key(code=0, *, scan=0, up=False):
    flags = 2*int(up) | (4 if scan else 1 if 0x21<=code<=0x2e or code==0x5b else 0)
    return Input(1,Native(key=Key(code,scan,flags,0,None)))


def type_keys(value):
    value=value.replace('\r\n','\n')
    if not value or len(value)>4000 or '\0' in value:
        raise ValueError('输入文本无效')
    events=[]
    for unit, in struct.iter_unpack('<H',value.encode('utf-16-le')):
        if unit in (10,13,9):
            code = 9 if unit==9 else 13
            events.extend([key(code),key(code,up=True)])
        else:
            events.extend([key(scan=unit),key(scan=unit,up=True)])
    send(events)


KEYS={'ctrl':17, 'control':17, 'cmd':17, 'command':17, 'alt':18, 'option':18, 'shift':16, 'win':91,
      'return':13, 'enter':13, 'tab':9,'space':32,'escape':27,'esc':27,'delete':46,'backspace':8,
      'up':38,'down':40,'left':37,'right':39,'home':36,'end':35,'pageup':33,'pagedown':34,
      **{chr(n).lower():n for n in (*range(48,58),*range(65,91))},
      **{'f'+str(n+1):112+n for n in range(12)}}


def press(combo):
    codes = [KEYS.get(s.lower().strip()) for s in combo.split('+')]
    if not 1<=len(codes)<=5 or None in codes:
        raise ValueError('组合键无效')
    send([key(n) for n in codes]+[key(n,up=True) for n in reversed(codes)])


def move(x,y, *, virtual=False):
    width,height = metrics()
    if not virtual and not (0<=x<width and 0<=y<height):
        raise ValueError('坐标超出截图范围')
    if not api(user,'SetCursorPos',I,I,I)(int(x),int(y)):
        raise ValueError('当前桌面不允许移动指针')


def click(button='left',count=1):
    down,up={'left':(2,4),'right':(8,16),'middle':(32,64)}[button]
    if not 1<=count<=4:
        raise ValueError('点击次数无效')
    send([mouse(down),mouse(up)]*count)


def guid(text):
    return c.create_string_buffer(uuid.UUID(text).bytes_le)


def com(obj, index, *arguments):
    address = c.cast(obj, PTR(PTR(P)))[0][index]
    call = c.WINFUNCTYPE(c.c_long, P, *(arg[0] for arg in arguments))(address)
    if call(obj, *(arg[1] for arg in arguments)) < 0:
        raise OSError('UI Automation 操作失败')


def scalar(obj, index, kind=I):
    value = kind()
    com(obj,index,(PTR(kind),c.byref(value)))
    return value.value


def name_of(obj, index):
    bstr=scalar(obj,index,P)
    if not bstr:return ''
    try:
        return c.wstring_at(bstr)[:180]
    finally:
        api(automation,'SysFreeString',None,P)(bstr)


def window_for(app):
    front=api(user,'GetForegroundWindow',P)()
    if not app or app=='frontmost':
        if not front:
            raise ValueError('请先打开目标窗口')
        return front
    if not isinstance(app,str) or len(app)>120:
        raise ValueError('应用名称无效')
    targets=[]
    callback=c.WINFUNCTYPE(I,P,P)
    query=app.casefold().removesuffix('.exe')

    @callback
    def find(hwnd,_arg):
        if not api(user,'IsWindowVisible',I,P)(hwnd):
            return 1
        title=c.create_unicode_buffer(512)
        api(user,'GetWindowTextW',I,P,P,I)(hwnd,title,len(title))
        if not title.value:
            return 1
        matches=title.value.casefold()==app.casefold()
        if not matches:
            pid=U()
            api(user,'GetWindowThreadProcessId',U,P,P)(hwnd,c.byref(pid))
            handle=api(kernel,'OpenProcess',P,U,I,U)(0x1000,0,pid)
            if handle:
                try:
                    text=c.create_unicode_buffer(2048)
                    length=U(len(text))
                    if api(kernel,'QueryFullProcessImageNameW',I,P,U,P,P)(handle,0,text,c.byref(length)):
                        matches=Path(text.value).stem.casefold()==query
                finally:
                    api(kernel,'CloseHandle',I,P)(handle)
        if matches:targets.append(hwnd)
        return 1
    api(user,'EnumWindows',I,callback,P)(find,None)
    if front in targets:return front
    if len(targets)!=1:
        raise ValueError('请切到目标窗口后重试')
    return targets[0]


def elements(options):
    hwnd = window_for(options.get('app'))
    observed = []
    refs = []
    with ExitStack() as cleanup:
        ole.CoInitializeEx(None,0)
        cleanup.callback(ole.CoUninitialize)

        def object_at(obj, index, *args):
            result=P()
            com(obj,index,*args,(PTR(P),c.byref(result)))
            if result.value:
                cleanup.callback(com,result,2)
                return result
            return None

        tree=P()
        api(ole,'CoCreateInstance',c.HRESULT,P,P,U,P,P)(
            guid('ff48dba4-60ef-4201-aa87-54103eef594e'),None,1,
            guid('30cbe57d-d9d0-452a-ab13-7ac5ac4825ee'),c.byref(tree))
        if not tree.value:
            raise ValueError('无法启用系统辅助功能')
        cleanup.callback(com,tree,2)
        walker=object_at(tree,14)
        root=object_at(tree,6,(P,hwnd))
        if not root or not walker:
            raise ValueError('请先打开应用窗口')
        deadline=time.monotonic()+10
        visited=0

        def walk(el, depth=0):
            nonlocal visited
            visited+=1
            if depth>20 or visited>580 or time.monotonic()>deadline:return
            bounds=w.RECT()
            try:
                if scalar(el,35):return  # Do not read password fields or their children.
                visible = not scalar(el,38)
                if visible:
                    com(el,43,(P,c.byref(bounds)))
                    role=name_of(el,22)
                    title=name_of(el,23)
                    identity=name_of(el,29)
                    kind=scalar(el,21)
                    if title or identity or kind not in (50025,50026,50033,50034):
                        item=dict(i=len(refs),role=role,title=title,identifier=identity,controlType=kind,
                                  x=bounds.left,y=bounds.top,w=bounds.right-bounds.left,
                                  h=bounds.bottom-bounds.top,enabled=bool(scalar(el,28)))
                        observed.append(item)
                        refs.append(el)
                sub=object_at(walker,4,(P,el))
                while sub and visited<580 and len(observed)<350 and time.monotonic()<deadline:
                    walk(sub,depth+1)
                    sub=object_at(walker,6,(P,sub))
            except OSError:
                return
        walk(root)
        if not refs:
            raise ValueError('无法读取此窗口，请使用截图')
        for row in observed:
            stable=(hwnd,row['identifier'],row['role'],row['title'],row['x'],row['y'],row['w'],row['h'])
            row['_state']=hashlib.sha256(json.dumps(stable).encode()).hexdigest()
        if 'id' not in options:
            return {'elements':observed,'app':options.get('app') or 'frontmost'}
        index=options['id']
        if (type(index) is not int or not 0<=index<len(refs) or
                options.get('expected')!=observed[index]['_state']):
            raise ValueError('窗口已变化，请重新读取控件')
        target=refs[index]
        info=observed[index]
        if not info['enabled']:
            raise ValueError('控件不可用')
        change='value' in options
        kind, iid = ((10002,'a94cd8b1-0844-4cd6-9d2d-640537ab39e9') if change else
                     (10000,'fb377fbe-8ea6-46d5-9c73-6499642d3059'))
        try:
            pattern=object_at(target,14,(I,kind),(P,guid(iid)))
        except OSError:
            pattern=None
        if not pattern and not change and info['controlType'] in (50002,50000):
            # Win32 AUTO(CHECKBOX) and toggle buttons support Toggle, not Invoke.
            try:
                pattern=object_at(target,14,(I,10015),(P,guid('94cf8058-9b8d-4ab9-8bfd-4cd0a33c8c70')))
            except OSError:
                pattern=None
        if pattern:
            if change:
                if scalar(pattern,5):
                    raise ValueError('控件只读')
                com(pattern,3,(w.LPCWSTR,options['value']))
            else:
                com(pattern,3)
        elif (not change and hwnd==window_for(None) and info['w']>0 and info['h']>0):
            x,y=info['x']+info['w']//2,info['y']+info['h']//2
            hit=api(user,'WindowFromPoint',P,w.POINT)(w.POINT(x,y))
            if api(user,'GetAncestor',P,P,U)(hit,2)!=hwnd:
                raise ValueError('目标已被遮挡')
            move(x,y,virtual=True)
            click()
        else:
            raise ValueError('控件不支持此操作')
        return {'ok':True}


def perform(name, options):
    if hasattr(user,'SetProcessDpiAwarenessContext'):
        api(user,'SetProcessDpiAwarenessContext',I,P)(P(-4))
    else:
        api(user,'SetProcessDPIAware',I)()
    if name=='computer_screenshot':return screenshot()
    if name in ('computer_elements','computer_set_value','computer_click_element'):
        return elements(options)
    if name=='computer_type':
        type_keys(options['text'].replace('\r\n','\n'))
    elif name=='computer_key':
        press(options['key'])
    elif name in ('computer_click','computer_scroll','computer_move','computer_drag'):
        if name!='computer_scroll' or 'x' in options:
            move(options['x'],options['y'])
        if name=='computer_click':
            click(options.get('button','left'),options.get('clickCount',1))
        elif name=='computer_scroll':
            direction=options.get('direction','down')
            delta=min(10,max(1,int(options.get('amount',3))))*120
            send([mouse(0x1000 if direction in ('left','right') else 0x800,
                        delta if direction in ('up','right') else -delta)])
        elif name=='computer_drag':
            send([mouse(2)])
            try:
                for i in range(1,19):
                    move(*(options[a]+(options[b]-options[a])*i/18 for a,b in (('x','toX'),('y','toY'))))
                    time.sleep(.015)
            finally:
                send([mouse(4)])
    else:
        raise ValueError('操作无效')
    return {'ok':True}


if __name__ == '__main__':
    try:
        request=json.loads(sys.stdin.buffer.read(1024*1024))
        print(json.dumps(perform(request['name'],request['arguments'])))
    except ValueError as exc:
        print(json.dumps({'error':str(exc)[:160]}))
    except (KeyError,TypeError,OSError,AttributeError):
        print(json.dumps({'error':'请检查目标窗口和系统权限'}))
