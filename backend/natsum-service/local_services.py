"""Live, user-owned configuration for loopback services."""
from host_platform import WINDOWS, lock_exclusive
import http.client
import json
import os
import host_fs as fs
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from omlx import ModelError

FIELDS={"omlxBaseUrl","splashBaseUrl","deeksuckBaseUrl","omlxSettings","modelCatalog","modelPolicy"}
def settings():
    name=os.environ.get("NATSUM_SERVICES_CONFIG")
    if not name:return {}
    try:
        value=json.loads(Path(name).read_text())
        return value if isinstance(value,dict) else {}
    except FileNotFoundError:return {}
    except (OSError,ValueError) as error:raise ModelError(503,"invalid_service_config","本地服务配置无法读取") from error

def endpoint(name, default_port=None):
    cfg=settings()
    base=cfg.get(name+"BaseUrl")
    port=cfg.get(name+"Port",default_port)
    if not base:
        if port is None:return None
        base=f"http://127.0.0.1:{port}"
    return parse_endpoint(base,allow_remote=name=="deeksuck")

def parse_endpoint(base,*,allow_remote=False):
    if not isinstance(base,str) or any(ord(c)<32 for c in base):raise ModelError(400,"invalid_endpoint","服务地址无效")
    parsed=urlsplit(base)
    if (parsed.scheme not in ("http","https") or (parsed.hostname not in ("localhost","127.0.0.1","::1") and not (allow_remote and parsed.scheme=="https" and parsed.hostname))
        or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ModelError(400,"local_endpoint_required","服务地址须为本机回环 HTTP 或 HTTPS 地址")
    try: port=parsed.port if parsed.port is not None else (443 if parsed.scheme=="https" else 80)
    except ValueError as error:raise ModelError(400,"invalid_endpoint","服务端口无效") from error
    if not 1<=port<=65535:raise ModelError(400,"invalid_endpoint","服务端口无效")
    prefix=parsed.path.rstrip("/")
    if prefix.endswith("/v1"):prefix=prefix[:-3]
    return {"scheme":parsed.scheme,"host":parsed.hostname,"port":port,"prefix":prefix,"url":base.rstrip("/")}

def connection(target,timeout=10):
    # Windows OpenSSL can miss SSL_CERT_FILE for non-ASCII profile paths.
    # Explicit loading accepts Unicode and preserves the native Windows roots.
    if WINDOWS and target['scheme']=='https' and os.environ.get('SSL_CERT_FILE'):
        import ssl
        context=ssl.create_default_context()
        context.load_verify_locations(cafile=os.environ['SSL_CERT_FILE'])
        context.set_alpn_protocols(['http/1.1'])
        return http.client.HTTPSConnection(target['host'],target['port'],timeout=timeout,context=context)
    cls=http.client.HTTPSConnection if target["scheme"]=="https" else http.client.HTTPConnection
    return cls(target["host"],target["port"],timeout=timeout)

def manage(params):
    if params.get("op","get")=="set":
        patch=params.get("patch")
        if not isinstance(patch,dict) or set(patch)-FIELDS:
            raise ModelError(400,"invalid_service_config","本地服务字段无效")
        for key,value in patch.items():
            if not isinstance(value,str) or len(value)>4096 or "\0" in value:raise ModelError(400,"invalid_service_config","服务配置值无效")
            if key.endswith("BaseUrl") and value:
                parse_endpoint(value,allow_remote=key=="deeksuckBaseUrl")
        target=os.environ.get("NATSUM_SERVICES_CONFIG")
        if not target:raise ModelError(409,"config_not_managed","请使用 Natsum 桌面启动器配置本地服务")
        path=Path(target);path.parent.mkdir(parents=True,exist_ok=True)
        with path.with_suffix(".lock").open("a+") as lock:
            lock_exclusive(lock)
            cfg=settings();cfg.update(patch)
            with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,delete=False) as temp:
                fs.fchmod(temp.fileno(),0o600);json.dump(cfg,temp,ensure_ascii=False,indent=2);temp.write("\n");name=temp.name
            os.replace(name,path)
    elif params.get("op","get")!="get":
        raise ModelError(400,"invalid_service_config","未知服务操作")
    cfg=settings()
    return {key:cfg.get(key,"") for key in FIELDS}

