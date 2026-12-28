"""The local host (never a cloud account) owns the knowledge service."""
import sqlite3
import threading
from omlx import ModelError

_lock=threading.Lock()


def get_library(server):
    owner=getattr(server,'owner',server)
    with _lock:
        if not getattr(owner,'data_root',None):raise ValueError('本机资料目录尚未就绪')
        if getattr(owner,'knowledge',None) is None:
            from .library import Library
            owner.knowledge=Library(owner.data_root)
    return owner.knowledge


def handle(server,params,*,bridge=None):
    try:
        library = get_library(server)
        if params.get("op") == "browserImport":
            from .browser import import_page
            return import_page(library,server,bridge,params)
        return library.call(server.workspace,params)
    except (ValueError,TypeError,KeyError,OverflowError) as error:
        message=str(error) if isinstance(error,ValueError) and not isinstance(error,UnicodeError) else '知识库参数无效'
        raise ModelError(400,'knowledge_input',message[:200]) from error
    except (OSError,sqlite3.Error) as error:
        raise ModelError(503,'knowledge_busy','本机资料暂时无法访问，请检查磁盘空间和权限') from error
