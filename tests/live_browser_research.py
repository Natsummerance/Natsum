"""Run with the real Gloom desktop and an isolated local, cookie-gated article.

No existing browser profile, login, user conversation or internet is needed.
"""
from contextlib import ExitStack
import http.server
import json
from ipaddress import ip_address
import os
import re
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/natsum-service"))
from history import History
from knowledge import browser
from local_features import workspace_features
from model_services import LocalModelServices
from native_browser import browser_owner
from service import Server, Workspace


def run(web):
    with ExitStack() as stack:
        home = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="natsum-electron-owner-"))).resolve()
        state = home / ".natsum"
        project = home / "work"
        for path in (state, project):
            path.mkdir()
        os.environ.update(HOME=str(home), NATSUM_DATA_ROOT=str(state),
                          NATSUM_SERVICES_CONFIG=str(state / "services.json"))
        code = uuid4().hex
        credential = secrets.token_urlsafe()
        trace = []
        # Use only our own private interface, never an existing intranet server.
        addresses = [subprocess.run(["/usr/sbin/ipconfig", "getifaddr", dev],
                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout.strip()
                     for dev in ("en0", "en1", "en2")]
        address = next(ip for ip in addresses if ip and ip_address(ip).is_private
                       and not ip_address(ip).is_loopback and not ip_address(ip).is_link_local)

        class Site(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                if self.client_address[0] != address or self.headers.get("Host") != root.removeprefix("http://"):
                    self.send_error(403)
                    return
                request = urlsplit(self.path)
                if request.path == "/enter":
                    self.send_response(302)
                    self.send_header("Set-Cookie", "isolated=" + credential + "; Path=/; HttpOnly; SameSite=Lax")
                    self.send_header("Location", "/page")
                    self.end_headers()
                    trace.append("session")
                    return
                if request.path not in ("/page", "/search"):
                    self.send_error(404)
                    return
                if self.headers.get("Cookie") != "isolated=" + credential:
                    self.send_error(401)
                    return
                query = parse_qs(request.query).get("q", [""])[0]
                html = ("<title>验收资料</title><main>按登录态读取本机测试站点的资料 " + code + query +
                        "<div hidden>NEVER_READ</div><a href='/page'>查看资料</a>"
                        "<form action='/search'><input type='text' name='q' aria-label='Search source'>"
                        "<button type='submit'>Search my notes</button></form>"
                        "<input type='password' value='NEVER_READ'></main>").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                trace.append("query" if query else "read")

        site = stack.enter_context(http.server.ThreadingHTTPServer((address, 0), Site))
        root = "http://%s:%d" % (address, site.server_port)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        models = LocalModelServices(1, "", "", "")
        models.primary.models = lambda: []
        models.splash.models = lambda: []
        workspace = Workspace(str(project))
        frontend = Workspace(str(web.resolve()))
        stack.callback(workspace.close)
        stack.callback(frontend.close)
        server = stack.enter_context(Server(port, workspace, "http://127.0.0.1:%d" % port,
                                            frontend=frontend, omlx=models, title_provider=lambda _: None))
        server.data_root = str(state)
        server.history = History(str(state / "natsum.sqlite"), str(project), frontend.root)
        stack.callback(server.history.close)
        for owner in (site, server):
            thread = threading.Thread(target=owner.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(owner.shutdown)
        workspace_features(server).call({"service": "runtime", "method": "describe", "args": []})
        receipt = state / "features" / "source-owner.json"
        assert receipt.exists()
        executable = ROOT / "runtime/deps/electron/darwin-arm64/Electron.app/Contents/MacOS/Electron"
        env = {k: v for k, v in os.environ.items() if k in (
            "HOME", "PATH", "SHELL", "LANG", "USER", "TMPDIR", "LOGNAME")}
        env.update(NATSUM_NODE=shutil.which("node"), NATSUM_ELECTRON_OWNER_FIXTURE=str(home),
                   NATSUM_ELECTRON_DATA_ROOT=str(state), NATSUM_ELECTRON_OWNER_FILE=str(receipt),
                   NATSUM_DATA_ROOT=str(state))
        process = subprocess.Popen([str(executable), "--no-proxy-server",
            str(ROOT / "backend/natsum-electron/bootstrap.mjs")], cwd=ROOT, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def quit_owned():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        stack.callback(quit_owned)
        host = browser_owner(server)
        deadline = time.monotonic() + 60
        while not host.hosts and time.monotonic() < deadline:
            if process.poll() is not None or (home / "failure.json").exists():
                if (home / "failure.json").exists():
                    print(json.loads((home / "failure.json").read_bytes())["error"][:129])
                raise RuntimeError("Gloom browser host unavailable")
            time.sleep(.1)
        assert len(host.hosts) == 1
        chrome = os.getenv("NATSUM_CHROME_FOR_TESTING")
        if chrome:
            # Only the test port range is narrowed. Never connect to another
            # running Gloom application, and never open a system profile.
            ports = subprocess.check_output(["/usr/sbin/lsof", "-nP", "-a", "-p", str(process.pid), "-iTCP",
                                             "-sTCP:LISTEN", "-Fn"], text=True)
            matches = re.findall(r"127\.0\.0\.1:(4782[1-4])\b", ports)
            assert len(matches) == 1
            extension = home / "ext"
            shutil.copytree(ROOT / "frontend/gloom-app/packages/desktop/resources/chrome-extension", extension)
            worker = extension / "service-worker.js"
            text = worker.read_text()
            line = "const BRIDGE_PORTS = [47821, 47822, 47823, 47824];"
            assert line in text
            worker.write_text(text.replace(line, "const BRIDGE_PORTS = [" + matches[0] + "];"))
            report = stack.enter_context((home / "test-chrome.log").open("w+"))
            chrome_process = subprocess.Popen([chrome, "--no-proxy-server", "--no-first-run",
                "--password-store=basic", "--use-mock-keychain", "--disable-default-apps",
                "--disable-component-update", "--enable-logging=stderr", "--disable-features=Translate",
                "--no-default-browser-check", "--disable-background-networking", "--disable-sync",
                "--user-data-dir=" + str(home / "chrome-user"), "--disable-extensions-except=" + str(extension),
                "--load-extension=" + str(extension), "--headless=new", root + "/enter"],
                env=env, stdout=subprocess.DEVNULL, stderr=report)
            def quit_chrome():
                if chrome_process.poll() is None:
                    chrome_process.terminate()
                    try:
                        chrome_process.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        chrome_process.kill()
                        chrome_process.wait()
            stack.callback(quit_chrome)
            workspace_features(server).electron_host_call("setting.update", [{"browserUseDefaultBrowser": "chrome"}])
        if os.getenv("NATSUM_BROWSER_TRACE") == "1":
            dispatch = host.dispatch

            def monitor(key, method, params, *args, **kwargs):
                result = dispatch(key, method, params, *args, **kwargs)
                error = result.get("error", {}) if isinstance(result, dict) else {}
                print(method, (params.get("command") or {}).get("method"),
                      error.get("code", ""), error.get("message", "")[:132], flush=True)
                if (params.get('command') or {}).get('method') == 'evaluate':
                    value = result.get('value')
                    print('projection', type(value).__name__, sorted(result), trace,
                          (sorted(value), len(value.get('text', '')), value.get('ready'),
                           urlsplit(value.get('url', '')).scheme) if isinstance(value, dict) else '', flush=True)
                return result
            host.dispatch = monitor
        active = SimpleNamespace(native_owner=server, runtime_context=dict(sessionId=uuid4().hex),
            knowledge_query="在 " + root + " 查阅测试资料", catalog_bridge=models,
            cancelled=threading.Event(), remote_client=False)
        assert not browser.enabled(active)
        def knowledge(op, **args):
            from contextlib import closing
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=60)) as connection:
                connection.request("POST", "/v1/natsum/knowledge",
                    json.dumps(dict(op=op, sessionId=active.runtime_context["sessionId"], **args)),
                    {"X-Natsum-Intent": "1", "Content-Type": "application/json", "Origin": server.origin})
                response = connection.getresponse()
                data = json.load(response)
                if response.status != 200:
                    raise RuntimeError(data.get("error", {}).get("message", "Knowledge request failed"))
                return data["value"]

        knowledge("setBrowser", enabled=True)
        assert browser.enabled(active)
        if chrome:
            deadline = time.monotonic() + 24
            while time.monotonic() < deadline:
                if chrome_process.poll() is not None:
                    report.seek(0)
                    print([s[:112] for s in report if 'ERROR' in s or 'FATAL' in s][:7])
                    raise RuntimeError("Isolated Chrome for Testing exited")
                descriptors = browser._host_call(active, "list", {})
                if any(d["type"] == "extension" for d in descriptors) and trace == ["session", "read"]:
                    break
                time.sleep(.5)
            print("browser backends", [(d["type"], d.get("metadata", {}).get("browserName"),
                  d.get("metadata", {}).get("defaultBrowserName")) for d in descriptors], trace, flush=True)
            if not any(d["type"] == "extension" for d in descriptors):
                report.seek(0)
                print([s[:176] for s in report if 'ERROR' in s or 'extension' in s][:9])
            assert browser._select(active)["type"] == "extension"
            first = browser.view(active, root + "/page")
        else:
            first = browser.view(active, root + "/enter")
        second = browser.view(active, root + "/search?q={query}", "长夜灯塔")
        book = knowledge("create", name="验收书目")["id"]
        item = knowledge("browserImport", book=book, url=root + "/page")
        assert knowledge("list", book=book)["sources"][0]["kind"] == "browser"
        assert code in str(knowledge("read", source=item["id"], seq=0))
        assert knowledge("browserImport", book=book, source=item["id"])["duplicate"]
        assert trace == ["session", "read"] + (["read"] if chrome else []) + ["query", "read", "read"]
        from kernel_mcp import NativeMcp
        active.browser_research=True
        active.runtime_context["permission"]="workspace-write"
        active.executor="pi"
        mcp=NativeMcp(None,active)
        def call(method,**args):
            row=mcp.rpc(dict(jsonrpc="2.0",id=1,method="tools/call",
                params={"name":"browser_"+method,"arguments":args}))["result"]
            assert not row.get("isError"),(method,row["content"][0]["text"])
            assert credential not in str(row) and "NEVER_READ" not in str(row)
            if method=="take_screenshot":
                assert row["content"][1]["data"].startswith("iVBOR")
            return json.loads(row["content"][0]["text"])
        try:
            call("navigate",url=root+"/page")
            form=call("snapshot")
            field=next(r["ref"] for r in form["elements"] if r.get("name")=="Search source")
            submit=next(r["ref"] for r in form["elements"] if r.get("name")=="Search my notes")
            call("type",ref=field,text="深海测绘")
            if os.getenv("NATSUM_BROWSER_TRACE"):
                state=mcp.desktop._execute(active,"evaluate",expression="""(() => {
                  const b=document.querySelector('button'),r=b.getBoundingClientRect();
                  return {active:document.activeElement?.tagName,filled:document.querySelector('input[name=q]').value==='深海测绘',
                          w:innerWidth,h:innerHeight,x:r.x,y:r.y,hit:document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.tagName};
                })()""",tabId=mcp.desktop.selected)
                print("pre-submit",state.get('value'),flush=True)
            call("click",ref=submit)
            for trial in range(9):
                observed=call("snapshot")
                if os.getenv("NATSUM_BROWSER_TRACE") and trial==1:
                    print("form",trace,str(observed.get("visible"))[:350],flush=True)
                if "深海测绘" in str(observed.get("visible")):break
                time.sleep(.15)
            else:raise AssertionError("No matching form result")
            call("take_screenshot")
            call("navigate",url=root+"/page",newTab=True)
            assert len(call("tabs",action="list")["tabs"])==2
            assert call("tabs",action="select",index=0)["tabs"][0]["selected"]
            assert len(call("tabs",action="close",index=1)["tabs"])==1
            knowledge("setBrowser", enabled=False)
            assert mcp.desktop.rpc(active,"browser_snapshot",{},mcp.current).get("isError")
        finally:
            mcp.desktop.close()
        try:
            browser.view(active, root + "/page")
            raise AssertionError("disabled browser accepted work")
        except ValueError:
            pass
        assert code in first["body"] and code + "长夜灯塔" in second["body"]
        assert second["links"][0]["url"] == root + "/page"
        assert all(value not in str((first, second)) for value in (credential, "NEVER_READ"))
        assert not host.requests
        print(json.dumps(dict(backend="Chrome MV3" if chrome else "Gloom IAB", gatedArticle=True, sessionReused=True,
                              noCredential=True, disabledRejected=True)))


if __name__ == "__main__":
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "frontend/gloom-app/natsum-web-dist")
