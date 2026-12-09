"""Fixed original conversation-share routes on the bound website."""
import re
BASE='/api/harness/shares'
IDENT=r'[A-Za-z0-9._~-]{1,128}'
UUID=r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}'
MAX_JSON=16*1024*1024
MAX_MULTIPART=50*1024*1024+256*1024


def json_route(method,path):
    if method=='GET':return path in (BASE+'/capabilities',BASE+'/mine') or re.fullmatch(BASE+'/'+IDENT+'/preview',path) is not None
    if method=='POST':return (path==BASE+'/preparations' or re.fullmatch(BASE+r'/(?:preparations/'+UUID+r'/confirm|'+IDENT+r'/continuation|mine/'+UUID+r'/(?:revoke|restore))',path) is not None)
    if method=='DELETE':return re.fullmatch(BASE+'/mine/'+UUID,path) is not None
    return False
