"""Desktop subset of DeekSuck backend/search.py. Only for synthetic proxy DNS."""
import base64
import http.client
import ipaddress
import secrets
import socket
import struct
import threading
import time

DOH_HOST, DOH_IP = 'dns.alidns.com', '223.5.5.5'
SYNTHETIC=(ipaddress.ip_network('198.18.0.0/15'),ipaddress.ip_network('2001:2::/48'))
_cache={}
_lock=threading.Lock()

class SearchError(ValueError):
    pass


def dns_name(data, offset):
    parts, visited, next_offset = [], set(), None
    for _ in range(64):
        if offset >= len(data) or offset in visited:
            raise SearchError('SEARCH_DNS_INVALID')
        visited.add(offset)
        size = data[offset]
        if size & 0xC0 == 0xC0:
            if offset + 1 >= len(data):
                raise SearchError('SEARCH_DNS_INVALID')
            if next_offset is None:
                next_offset = offset + 2
            offset = ((size & 0x3F) << 8) | data[offset + 1]
            continue
        if size & 0xC0 or offset + size + 1 > len(data):
            raise SearchError('SEARCH_DNS_INVALID')
        offset += 1
        if size == 0:
            return '.'.join(parts).lower(), next_offset if next_offset is not None else offset
        try:
            parts.append(data[offset:offset + size].decode('ascii'))
        except UnicodeError:
            raise SearchError('SEARCH_DNS_INVALID') from None
        offset += size
    raise SearchError('SEARCH_DNS_INVALID')


def dns_answers(data, host, transaction):
    if len(data) < 12 or len(data) > 4096:
        raise SearchError('SEARCH_DNS_INVALID')
    tid, flags, questions, answers, _, _ = struct.unpack('!HHHHHH', data[:12])
    if tid != transaction or flags & 0xFA0F != 0x8000 or questions != 1 or answers > 64:
        raise SearchError('SEARCH_DNS_INVALID')
    name, offset = dns_name(data, 12)
    if name != host or data[offset:offset + 4] != struct.pack('!HH', 1, 1):
        raise SearchError('SEARCH_DNS_INVALID')
    offset += 4
    rows = []
    for _ in range(answers):
        owner, offset = dns_name(data, offset)
        if offset + 10 > len(data):
            raise SearchError('SEARCH_DNS_INVALID')
        kind, klass, _, length = struct.unpack('!HHIH', data[offset:offset + 10])
        offset += 10
        if offset + length > len(data):
            raise SearchError('SEARCH_DNS_INVALID')
        value = None
        if klass == 1 and kind == 5:
            value, end = dns_name(data, offset)
            if end > offset + length:
                raise SearchError('SEARCH_DNS_INVALID')
        elif klass == 1 and kind == 1 and length == 4:
            value = str(ipaddress.ip_address(data[offset:offset + length]))
        rows.append((owner, kind, value))
        offset += length
    aliases = {host}
    for _ in range(8):
        following = {value for owner, kind, value in rows if owner in aliases and kind == 5 and value}
        if following <= aliases:
            break
        aliases.update(following)
    result=list(dict.fromkeys(value for owner,kind,value in rows if owner in aliases and kind==1 and value))
    if not result:raise SearchError('没有可用的公开地址')
    return result


def addresses(host,port,timeout):
    rows=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    # 系统代理的合成地址不能直接放行。只有全部返回值来自保留的
    # 基准测试网段才重查公开 DNS。内网、回环及混合结果仍由调用方拒绝。
    if not rows or not all(any(ipaddress.ip_address(row[4][0]) in net for net in SYNTHETIC) for row in rows):
        return rows
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return rows
    if host.replace('.','').isdigit() or any(not part or len(part)>63 for part in host.split('.')):
        raise SearchError('域名无效')
    with _lock:
        until,values=_cache.get(host,(0,None))
    if until<time.monotonic():
        tx=secrets.randbelow(65536)
        labels=b''.join(bytes([len(a)])+a.encode('ascii') for a in host.split('.'))+bytes(1)
        packet=struct.pack('!HHHHHH',tx,256,1,0,0,0)+labels+struct.pack('!HH',1,1)
        path='/dns-query?dns='+base64.urlsafe_b64encode(packet).decode().rstrip('=')
        conn=http.client.HTTPSConnection(DOH_HOST,timeout=min(timeout,6))
        conn._create_connection=lambda addr,t,*_:socket.create_connection((DOH_IP,443),t)
        try:
            conn.request('GET',path,headers={'Accept':'application/dns-message','Accept-Encoding':'identity'})
            reply=conn.getresponse()
            if reply.status!=200 or reply.getheader('content-type','').split(';')[0]!='application/dns-message':
                raise SearchError('公开域名解析失败')
            values=dns_answers(reply.read(4097),host,tx)
        finally:
            conn.close()
        with _lock:
            if len(_cache)>=300:_cache.pop(next(iter(_cache)))
            _cache[host]=(time.monotonic()+45,values)
    return [(socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP,'',(ip,port)) for ip in values]
