"""Read the same web tool catalog used by the private native MCP servers."""
from pathlib import Path


def status(server, features):
    script = Path(__file__).resolve().parents[1] / 'natsum-mcp/pi-web/native-server.mjs'
    tools = features.call({'service': 'nativeWeb', 'method': 'describe'}) if script.is_file() else []
    pool = server.native_actors
    actors = []
    if pool is not None:
        with pool.lock:
            for key, actor in pool.actors.items():
                web = actor.resources.web_process
                actors.append({'executor': key[2], 'connected': bool(
                    not actor.dead.is_set() and web is not None and web.poll() is None)})
    return {'installed': script.is_file() and bool(tools), 'tools': tools, 'actors': actors}
