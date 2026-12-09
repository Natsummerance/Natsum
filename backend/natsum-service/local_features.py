"""Expose the retained Gloom local services through Natsum's owned worker."""
import os
from pathlib import Path
from uuid import uuid4
from history import LocalWorker
from omlx import ModelError
class LocalFeatures(LocalWorker):
    def __init__(self,workspace,profile,origin=None,account_context=None):
        root=Path(__file__).resolve().parents[2]
        profile=Path(profile)/"features"
        profile.mkdir(parents=True,exist_ok=True,mode=0o700)
        env={k:v for k,v in os.environ.items() if k in ("PATH","LANG","TMPDIR","DISPLAY","WAYLAND_DISPLAY","XDG_RUNTIME_DIR","DBUS_SESSION_BUS_ADDRESS","WSL_DISTRO_NAME")}
        env.update(NATSUM_AUX_ROOT=str(profile),GLOOM_DATA_BASE_DIR=str(profile))
        if origin:env["NATSUM_LOCAL_ORIGIN"]=origin
        self.account_context=account_context or (lambda:None)
        super().__init__("本地功能",root/"backend/natsum-core/src/services-jsonl.mjs",workspace,env=env)
        self.refresh_account()

    def refresh_account(self):
        return self.exchange({'id':str(uuid4()),'op':'account','account':self.account_context()})
    def call(self,params):
        if (not isinstance(params,dict) or set(params)-{"service","method","args"}
            or params.get("service") not in ("tasks","platform","file","memory","skills","commands","hooks","automation","runtime")
            or not isinstance(params.get("method"),str)
            or not isinstance(params.get("args",[]),list)):
            raise ModelError(400,"invalid_local_service","本地功能参数无效")
        return self.exchange({"id":str(uuid4()),"op":"dispatch","account":self.account_context(),**params})

