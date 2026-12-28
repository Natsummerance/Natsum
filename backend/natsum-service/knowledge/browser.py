"""Read visible articles in the user's selected Gloom Browser backend.

A search opens exactly one new owned tab. No enumeration of the user's tabs,
form data, JavaScript supplied by a caller, cookies, or password-store access.
Intranet hosts have to be named by the local user. Never hand these URLs to a
public search engine when a browser is unavailable.
"""
from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import quote_plus,unquote,urlsplit,urlunsplit
from uuid import uuid4

from native_browser import browser_owner
from omlx import ModelError
from . import web
from .store import private_directory

_LOCK=threading.Lock()
_NEVER=re.compile(r'(^|[/?&._=-])(logout|logoff|signout|delete|remove|unsubscribe|confirm|oauth|authorize|revoke|reset-password|api-key|access_token|password|download)(?:[/?&._=-]|$)',re.I)
_PRIVATE_SUFFIXES=('.internal','.corp','.home','.intranet','.lan','.local','.localhost','.localdomain','.test','.private')
_SENSITIVE=re.compile(r'(?i)\bbearer\s+[^\s]+|\bsk-[\w-]{10,}|\beyJ[\w-]{12,}\.[\w-]+\.[\w-]+|(?:password|passwd|access_token|api[_-]?key|authorization|cookie)\s*[:=]\s*\S+')
# A static, read-only view projection. Do not interpolate URL/query/selector
# arguments into an expression. Displayed article text excludes hidden elements.
_VIEW="""(() => {
 const main=document.querySelector('article,main,[role=main]') || document.body;
 if (!main) return null;
 const visible=Array.from(main.querySelectorAll('a[href]')).filter(a=>a.getClientRects().length && a.innerText.trim());
 return {title:document.title.slice(0,256),url:location.href,
   text:main.innerText.slice(0,240000),ready:document.readyState,
   links:visible.slice(0,120).map(a=>({url:a.href.slice(0,2048),title:a.innerText.trim().slice(0,120)}))};
})()"""


def consent(root,enabled=None):
    if not root:return False
    folder=Path(root)/'plugins'
    target=folder/'browser-research.json'
    with _LOCK:
        if enabled is not None:
            if not isinstance(enabled,bool):raise ValueError('浏览器设置无效')
            private_directory(folder)
            with tempfile.NamedTemporaryFile(dir=folder,delete=False) as temp:
                temp.write(json.dumps({'enabled':enabled}).encode())
            os.replace(temp.name,target)
        try:
            return (not folder.is_symlink() and not target.is_symlink() and target.stat().st_size<100
                    and json.loads(target.read_bytes()).get('enabled') is True)
        except (OSError,ValueError,AttributeError):return False


def enabled(active):
    if getattr(active,'remote_client',False) or not getattr(active,'native_owner',None):return False
    server=active.native_owner
    return consent(getattr(getattr(server,'owner',server),'data_root',None))


def _url(value,request):
    if not isinstance(value,str) or not 1<=len(value)<=4096 or re.search(r'[\x00-\x20\\\x7f]',value):
        raise ValueError('需要完整的网页地址')
    p=urlsplit(value)
    host=(p.hostname or '').rstrip('.').lower().encode('idna').decode()
    if (p.scheme not in ('http','https') or not host or p.username is not None or p.password is not None
        or not re.fullmatch('[a-z0-9:._-]+',host) or '%' in p.netloc or host.endswith('.onion')
        or web.SECRET.search(unquote(value)) or _NEVER.search(unquote(p.path+'?'+p.query))):
        raise ValueError('仅支持不含凭据的网页查看链接')
    try:ip=ip_address(host)
    except ValueError:ip=None
    if ip and (ip.is_link_local or ip.is_loopback or ip.is_reserved or ip.is_unspecified or ip.is_multicast or
               getattr(ip,'ipv4_mapped',None)):
        raise ValueError('该地址不可用于浏览器检索')
    if (host in ('metadata.google.internal','localhost') or not ip and
        re.fullmatch(r'(?i)(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*',host)):
        raise ValueError('地址无效')
    internal=ip is not None or '.' not in host or host.endswith(_PRIVATE_SUFFIXES) or p.port not in (None,80,443)
    if internal:
        target=p.netloc.lower() if p.port not in (None,80,443) else p.hostname.lower()
        if not re.search(r'(?<![a-z0-9_.-])'+re.escape(target)+r'(?![a-z0-9_.:-])',request,re.I):
            raise ValueError('请在本机消息中明确指定要查阅的内网站点')
    return urlunsplit((p.scheme,p.netloc,p.path or '/',p.query,''))


def _host_call(active,method,params,*,closing=False,timeout=35):
    if not closing and (not enabled(active) or active.cancelled.is_set()):
        raise ValueError('浏览器操作已关闭或已取消')
    server=active.native_owner
    owner=browser_owner(server)
    workspace=str(server.workspace.root)
    identity=uuid4().hex
    # Validated local process, workspace, session and account supplied by the
    # controller, never by model input or a URL.
    payload={'sessionId':active.runtime_context['sessionId'],'workspaceKey':workspace,'workspacePath':workspace,
             'clientMode':'desktop-continuous',**params}
    try:
        return owner.dispatch(identity,method,payload,workspace,active.catalog_bridge,
                              cancelled=None if closing else active.cancelled,timeout=timeout)
    except ModelError as error:
        raise ValueError('浏览器暂未连接，请检查桌面端和所选浏览器') from error
    finally:
        with owner.lock:
            row=owner.requests.get(identity)
            if row and row['ready'].is_set() and 'error' not in row:owner.requests.pop(identity,None)


def _select(active):
    rows=_host_call(active,'list',{},timeout=6)
    if not isinstance(rows,list):raise ValueError('无法获取本机浏览器')
    default=next((row.get('metadata',{}).get('defaultBrowserName') for row in rows
                  if row.get('metadata',{}).get('defaultBrowserName')),None)
    matches=[row for row in rows if ((row.get('type')=='extension' and row.get('metadata',{}).get('browserName')==default)
             if default else row.get('type')=='iab')]
    if not matches and default == 'Google Chrome':
        # Unbranded Chromium and Chrome for Testing identify themselves as
        # Chromium. Never choose one in preference to the actual Chrome profile.
        matches = [row for row in rows if row.get('type') == 'extension'
                   and row.get('metadata', {}).get('browserName') == 'Chromium']
    if not matches:
        matches = [row for row in rows if row.get('type')=='iab']
    if len(matches)!=1:raise ValueError('所选浏览器未连接或有多个配置，请在浏览器设置中确认连接')
    return matches[0]


def view(active,url,query=None,*,limit=12):
    if type(limit)!=int or not 1<=limit<=30:raise ValueError('结果数量应为 1–30')
    if query:
        if '{query}' not in url:raise ValueError('站内搜索链接需要包含 {query}')
        # A site-specific search stays in this tab. Preserve intranet terms
        # without allowing a query to alter the destination or leak secrets.
        if (not isinstance(query,str) or not 1<=len(query.strip())<=500 or
                re.search(r'[\0-\x1f\x7f]',query) or web.SECRET.search(unquote(query)) or
                '{query}' in urlsplit(url).netloc):
            raise ValueError('站内关键词或链接无效')
        url=url.replace('{query}',quote_plus(query.strip()))
    original=_url(url,active.knowledge_query)
    chosen=_select(active)
    scope='research-'+uuid4().hex
    scoped = chosen.get('metadata', {}).get('controlScopes') == '1'
    context={'browserId':chosen['id'],'browserGeneration':chosen['generation']}
    if scoped:
        context['controlScopeId'] = scope

    def execute(method,closing=False,**params):
        value=_host_call(active,'execute',dict(context,requestId=uuid4().hex,command={'method':method,**params}),
                         closing=closing,timeout=4 if closing else 30)
        if not isinstance(value,dict) or not value.get('ok'):
            raise ValueError('无法打开网页，请检查浏览器连接和网站授权')
        return value

    tab = None
    try:
        if scoped:
            execute('openScope')
        created=execute('newTab')
        tab=created.get('tab',{}).get('tabId')
        if not tab:raise ValueError('未创建独立的浏览器标签页')
        execute('navigate',tabId=tab,url=original)
        deadline=time.monotonic()+14
        previous=None
        value=None
        while time.monotonic()<deadline:
            if active.cancelled.wait(.45):raise ValueError('已取消')
            value=execute('evaluate',tabId=tab,expression=_VIEW).get('value')
            if not isinstance(value,dict):continue
            text=value.get('text','').strip()
            if value.get('ready')=='complete' and len(text)>25 and previous==text:break
            previous=text
        if not isinstance(value,dict) or not value.get('text','').strip():raise ValueError('页面暂无可读正文')
        if not enabled(active):raise ValueError('浏览器操作已关闭')
        target=_url(value['url'],active.knowledge_query)
        if urlsplit(target).hostname!=urlsplit(original).hostname:
            raise ValueError('网站已跳转到其他域名，请直接指定最终页面')
        links=[]
        for item in value.get('links',[]):
            try:link=_url(item['url'],active.knowledge_query)
            except (ValueError,UnicodeError,KeyError):continue
            if not any(x['url']==link for x in links):
                links.append({'title':_SENSITIVE.sub('[已隐藏]',item['title']),'url':link})
            if len(links)==limit:break
        title=_SENSITIVE.sub('[已隐藏]',value['title'])
        body=_SENSITIVE.sub('[已隐藏]',value['text'].strip())
        if web.BLOCKED.search(title) or web.BLOCKED.search(body[:200]):raise ValueError('请先在所选浏览器完成登录或验证')
        return {'url':target,'title':title,'body':body,'links':links}
    finally:
        with suppress(ValueError,KeyError,OSError):
            if scoped:
                execute('releaseScope',closing=True,closeTabs=True)
            elif tab:
                # The official Chrome/Edge extension has no openScope command.
                # Release only this tool's new tab, never the session's other tabs.
                execute('close',tabId=tab,closing=True)


def save(service, book, page, *, source=None):
    name = page["title"] or "网页"
    item = service.store.ingest(book, page["body"].encode(), "page.txt", kind="txt", label=name[:120],
                                origin=page["url"], replace=source, via_browser=True)
    service.wake.set()
    return item


def import_page(service, server, bridge, params):
    """The local dialog explicitly names one URL. Never retry it over public fetch."""
    from types import SimpleNamespace
    from .store import scope
    sid, book = params.get("sessionId"), params.get("book")
    if not isinstance(sid, str) or not sid or len(sid) > 256:
        raise ValueError("请先打开本机会话")
    source = params.get("source")
    url = params.get("url")
    with service.store.db() as db:
        scope(db, book, [source] if source else [])
        if source:
            row = db.execute("SELECT origin,kind FROM sources WHERE id=?", (source,)).fetchone()
            if not row or row["kind"] != "browser":
                raise ValueError("不是浏览器导入的来源")
            url = row["origin"]
    if not isinstance(url, str):
        raise ValueError("请输入要导入的链接")
    active = SimpleNamespace(native_owner=server, catalog_bridge=bridge, runtime_context={"sessionId": sid},
                             cancelled=threading.Event(), knowledge_query=url, remote_client=False)
    if not enabled(active):
        raise ValueError("请在设置中启用浏览器控制")
    return save(service, book, view(active, url), source=source)
