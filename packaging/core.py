"""Assemble the distributable web application and portable kernel modules from a built checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
WEB=ROOT/"frontend/gloom-app"
MODULES=WEB/"node_modules"
OUT=ROOT/".release"
SKIP={"provider-builtin.json.lock",".git","__pycache__","node_modules",".cache",".DS_Store","test","tests","fixtures","coverage"}
def dependencies(roots):
    seen=set()
    pending=[(MODULES,name) for name in roots]
    while pending:
        start,name=pending.pop()
        options=[start/name] if start==MODULES else [start/"node_modules"/name,*[d/"node_modules"/name for d in start.parents if MODULES in d.parents or d==WEB]]
        pkg=next((path for path in options if (path/"package.json").is_file()),None)
        if pkg is None: raise ValueError("Missing installed runtime dependency "+name)
        if pkg in seen: continue
        seen.add(pkg)
        manifest=json.loads((pkg/"package.json").read_text())
        pending += [(pkg,key) for key in manifest.get("dependencies",{}) if key not in manifest.get("optionalDependencies",{})]
        # Native packages such as the original keyring load their matching
        # optional platform package at import time, before any method is used.
        # Retain installed optional runtimes; never install or invent a target.
        for key in manifest.get('optionalDependencies',{}):
            candidates=[pkg/'node_modules'/key,MODULES/key]
            if any((candidate/'package.json').is_file() for candidate in candidates):pending.append((pkg,key))
        pending += [(pkg,key) for key in manifest.get("peerDependencies",{}) if (MODULES/key/"package.json").is_file()]
    return seen

def verify_archive(path, files):
    """Check the resolved runtime tree, including nested and optional npm packages."""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        missing = files.keys() - set(names)
        extra = set(names) - files.keys()
        if missing or extra or len(names) != len(files):
            example = ', '.join(sorted(missing or extra)[:3])
            raise ValueError(f"Wrong core contents: {len(missing)} missing, {len(extra)} extra "
                             f"({example or 'duplicate members'}). Rebuild with the matching packaging/core.py flags.")
        for name, source in files.items():
            if archive.getinfo(name).file_size != source.stat().st_size or archive.read(name) != source.read_bytes():
                raise ValueError("Stale core member, rebuild before packaging: " + name)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument('--core-dir', type=Path, default=OUT)
    cli.add_argument('--web-dist', type=Path)
    cli.add_argument('--electron', action='store_true')
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = cli.parse_args(argv)
    out = args.core_dir.resolve()
    files={}
    def tree(start, dest=None, exclude=()):
        if start.is_file():
            files[str(dest or start.relative_to(ROOT))]=start
            return
        for parent,dirs,names in os.walk(start):
            dirs[:]=[d for d in dirs if d not in SKIP and d not in exclude and not d.startswith(".")]
            for n in names:
                if n.startswith(".") or n.endswith((".map",".pyc",".tsbuildinfo")) or n.startswith("test_"): continue
                p=Path(parent)/n
                if p.parent.parent==ROOT/'backend' and (n.startswith(('test-', 'mock-')) or n.endswith('.test.mjs')):
                    continue
                if p.is_file(): files[str((Path(dest)/p.relative_to(start)) if dest else p.relative_to(ROOT))]=p
    web = args.web_dist.resolve(strict=True) if args.web_dist else WEB / 'natsum-web-dist'
    tree(web, Path("frontend/gloom-app/natsum-web-dist"))
    tree(WEB/"package.json")
    # Knowledge uses the same pinned PDF.js as Gloom. Text extraction needs
    # no native canvas package and opens no network or system font paths.
    for part in ('package.json','LICENSE','legacy/build/pdf.mjs','legacy/build/pdf.worker.mjs',
                 'cmaps','standard_fonts'):
        tree(MODULES/'pdfjs-dist'/part, Path('node_modules/pdfjs-dist')/part)
    tree(ROOT/"scripts/run_local.py")
    tree(ROOT/"backend/natsum-electron/private-project-ports.mjs")
    tree(ROOT/"design", exclude=("__pycache__",))
    tree(ROOT/"backend/kernel_endpoint.py")
    tree(ROOT/"backend/native-runtime.mjs")
    tree(ROOT/"backend/native-cc-switch.mjs")
    tree(ROOT/"backend/natsum-version.json")
    # 浏览器和电脑控制由同一原生入口启动。使用工具包自己的锁文件，不能混用前端的 Playwright 版本。
    tools=ROOT/"backend/natsum-tools"
    tree(tools)
    for folder,entry in json.loads((tools/"package-lock.json").read_text())["packages"].items():
        if not folder:continue
        package=tools/folder
        if (not folder.startswith("node_modules/") or not package.resolve().is_relative_to((tools/"node_modules").resolve())
                or not (package/"package.json").is_file()
                or json.loads((package/"package.json").read_text())["version"]!=entry["version"]):
            raise ValueError("Missing or mismatched locked browser dependency: "+folder)
        tree(package)
    tree(ROOT/"backend/natsum-electron")
    tree(ROOT/'backend/natsum-core/public-share')
    for part in ("natsum-service","natsum-core/src","natsum-mcp","natsum-pi/dist","natsum-workflow","natsum-zcode",
                 "natsum-dsh/local-compactor", "natsum-dsh/full-host-plugins", "natsum-source-server"):
        tree(ROOT/"backend"/part)
    for part, names in {"codex":["run.mjs","package.json","package-lock.json"],"claude":["run.mjs","package.json","package-lock.json"],
                        "dsh":["runner.mjs","natsum.patch.yml","presets.patch.yml"],"opencode":["runner.mjs","main.py"],"loop":["main.py"]}.items():
        for n in names: tree(ROOT/"backend"/("natsum-"+part)/n)
    tree(ROOT/"backend/natsum-claude/runtime")
    tree(ROOT/"backend/natsum-deeksuck")
    for kernel in ("pi","zcode","codex","claude","dsh","opencode","loop"): tree(ROOT/"backend"/("natsum-"+kernel)/"capabilities.json")
    # 原生适配器及权限扩展必须和其共享transport一起发布，不能只携带旧runner。
    for kernel in ("pi","zcode","codex","claude","dsh","opencode","loop"):
        for source in (ROOT/"backend"/("natsum-"+kernel)).iterdir():
            if (source.is_file() and source.suffix in ('.mjs','.py','.ts') and
                    not source.name.startswith(('test_', 'test-', 'mock-', 'build-', 'build.', 'rebuild-')) and
                    not source.name.endswith('.test.mjs')):
                tree(source)
    for part in ('dist', 'assets', 'src', 'build.mjs', 'main.ts', 'package.json', 'LICENSE', 'upstream.json', 'README.md'):
        pocket=ROOT/'backend/natsum-pocket'/part
        if pocket.exists():tree(pocket)
    roots=["@modelcontextprotocol/sdk","ajv","typescript","yaml","zod","node-pty","ws","ssh2"]
    if args.electron:
        product=json.loads((ROOT/'docs/electron-product-entry.json').read_text())
        roots+=product['externalNpmRoots']
        # Keep the signed-in browser connector in the verified, replaceable core.
        tree(WEB/'packages/desktop/resources/chrome-extension')
        for name in product['requiredTrees']:
            if not (ROOT/name).is_dir():raise FileNotFoundError('Missing original Electron owner tree: '+name)
        for name in product['requiredFiles']:
            if not (ROOT/name).is_file():raise FileNotFoundError('Missing original Electron owner file: '+name)
        if not (web/'assets/electron/natsum.html').is_file():
            raise FileNotFoundError('Build and stage the matching original Electron renderer first')
    for pkg in dependencies(roots):
        tree(pkg, Path("node_modules")/pkg.relative_to(MODULES))
    for name in ('upstream-lock.json', 'runtime-lock.json', 'file-tools-lock.json', 'zcode-runtime-lock.json',
                 'pi-runtime-lock.json', 'pi-native-package-lock.json', 'chisel-runtime-lock.json',
                 'zcode-linux-native-lock.json', 'compaction-source-lock.json','desktop-assets-lock.json'):
        tree(ROOT/'docs'/name)
    for p in [ROOT/"LICENSE",ROOT/"NOTICE.md",WEB/"LICENSE",WEB/"NOTICE.md",WEB/"THIRD-PARTY-NOTICES.md",ROOT/"backend/natsum-workflow/ZCODE-LICENSE", ROOT/"frontend/dumps-host/public/LICENSE-Dumps.txt", ROOT/"backend/natsum-pi/upstream/LICENSE"]:
        if p.is_file(): tree(p,Path("licenses")/p.relative_to(ROOT))
    assert (web/"natsum.html").is_file() and (ROOT/"backend/natsum-pi/dist/main.mjs").is_file()
    required = ['backend/natsum-tools/computer-action.mjs','backend/natsum-service/desktop_control.py',
                'backend/natsum-service/win_computer.py','backend/natsum-tools/native-server.mjs','backend/natsum-tools/browser-server.mjs',
                'backend/natsum-tools/computer-server.mjs','backend/natsum-tools/computer-use.mjs',
                'backend/natsum-tools/node_modules/@playwright/mcp/package.json',
                'backend/natsum-mcp/pi-web/server.mjs','backend/natsum-mcp/pi-web/native-server.mjs',
                'backend/native-runtime.mjs', 'backend/native-cc-switch.mjs', 'backend/natsum-pi/native-runner.mjs',
                'backend/natsum-service/auxiliary.py', 'backend/natsum-service/pi_config.py',
                'backend/natsum-service/cc_switch.py',
                'backend/natsum-service/titles.py', 'backend/natsum-pi/quality-compaction.ts',
                'backend/natsum-pi/compaction-extension.ts', 'backend/natsum-dsh/compaction.mjs',
                'backend/natsum-dsh/local-compactor/index.mjs',
                'backend/natsum-dsh/local-compactor/diagnostics.mjs', 'docs/compaction-source-lock.json',
                'backend/natsum-pi/permission-extension.ts', 'backend/natsum-pocket/dist/main.mjs',
                'backend/natsum-pocket/assets/apple-touch-icon.png',
                'backend/natsum-pocket/assets/icon-192.png', 'backend/natsum-pocket/assets/icon-512.png',
                'backend/natsum-pocket/LICENSE']
    required += ['backend/natsum-service/native_control.py', 'backend/natsum-service/zcode_home.py',
                 'backend/natsum-mcp/pi-web/local-web-core.mjs', 'backend/natsum-mcp/pi-web/public-network.mjs',
                 'backend/natsum-service/native_fetch.py', 'backend/natsum-service/native_usage.py',
                 'backend/natsum-dsh/full-gateway.mjs', 'backend/natsum-dsh/native-admission.mjs',
                 'backend/natsum-dsh/upstream-connection-rpc.mjs',
                 'backend/natsum-core/src/upstream-services.mjs', 'backend/natsum-core/src/upstream-bots.mjs',
                 'node_modules/node-pty/lib/index.js', 'node_modules/node-pty/prebuilds/darwin-arm64/pty.node',
                 'node_modules/node-pty/prebuilds/darwin-arm64/spawn-helper',
                 'backend/natsum-dsh/dsh-dependencies.mjs', 'backend/natsum-dsh/presets.patch.yml', 'scripts/run_local.py',
                 'frontend/gloom-app/package.json', 'backend/natsum-source-server/dist/package.json',
                 'backend/natsum-source-server/dist/server-cli.js', 'backend/natsum-source-server/dist/server-core.js']
    required += ['backend/natsum-electron/private-project-ports.mjs',
                 'backend/natsum-service/host_platform.py', 'backend/natsum-service/host_fs.py',
                 'backend/natsum-service/host_process.py', 'backend/natsum-service/win_files.py']
    # 2026-12-10 热修文件：natsum-service 与 natsum-core/src 虽为整目录拷贝，
    # 但参照 presets.patch.yml 漏进 allowlist 的教训，运行期关键文件必须显式
    # 进入 required——任何过滤规则或目录调整把它们排除时，打包立刻报错而不是
    # 在升级重打包后静默丢失热修。
    required += ['backend/natsum-service/native_history.py', 'backend/natsum-service/native_services.py',
                 'backend/natsum-service/native_projection.py', 'backend/natsum-service/remote.py', 'backend/natsum-service/pocket-link.mjs', 'backend/natsum-service/native_attachments.py', 'backend/natsum-service/idle_tasks.py','backend/natsum-service/saved_workflows.py','backend/natsum-service/native_details.py',
                 'backend/natsum-core/src/service-events.mjs', 'backend/natsum-core/src/services-jsonl.mjs']
    # In-tree service and CLI adapters in the editable source manifest are
    # runtime dependencies. Missing one must stop assembly before signing.
    source_manifest=json.loads((ROOT/'packaging/source-manifest.json').read_text())
    required+=[name for name in source_manifest['required'] if name.startswith('backend/natsum-')
               and not name.startswith('backend/natsum-deeksuck/') and name.endswith(('.py','.ts','.mjs'))]
    if args.electron:
        required+=product['requiredFiles']+[
            'backend/natsum-version.json','backend/natsum-service/service.py',
            'backend/natsum-service/native_services.py','backend/natsum-electron/dist/main/index.js',
            'backend/natsum-service/kernel_install.py', 'backend/natsum-service/kernel_archive.py',
            'backend/natsum-electron/dist/host/index.js','frontend/gloom-app/natsum-web-dist/assets/electron/natsum.html',
            *('node_modules/'+name+'/package.json' for name in product['externalNpmRoots'])]
    required += ['backend/natsum-mcp/pi-web/retrieval-client.mjs',
                 'backend/natsum-dsh/retrieval-client.mjs',
                 'backend/natsum-service/provider_wire/__init__.py',
                 'node_modules/pdfjs-dist/legacy/build/pdf.worker.mjs',
                 *('backend/natsum-service/knowledge/'+name for name in (
                     '__init__.py','chapter.py','chapter_review.py','channels.py','documents.py','e5.mjs','library.py',
                     'kSimplifiedVariant.txt','UNICODE-LICENSE.txt','onion-directory.json',
                     'browser.py','neural.py','packs.json','pdf.mjs','plugin.py','public-search.mjs',
                     'citations.py','collection_scope.py','corpus.py','corpus_quotes.py','corpus_search.py','corpus_semantic.py','corpus_text.py',
                     'craft.py','identity.py','research_turn.py','revision.py','sequences.py','source_review.py','study.py','synthesis.py','terminology.py','reading_links.py','attribution.py','transfer.py',
                     'relay.py','retrieval.py','store.py','tools.py','tor.py','tor-sources.json','web.py','web_evidence.py','dns.py','publications.py'))]
    if args.electron:
        required += ['frontend/gloom-app/packages/desktop/resources/chrome-extension/manifest.json']
    if any(path.endswith(('.onnx','.safetensors')) or '/tor-expert-bundle-' in path for path in files):
        raise ValueError('Optional retrieval plugins must not be embedded in core')
    missing = [name for name in required if name not in files]
    if missing:raise FileNotFoundError('Missing release input: ' + ', '.join(missing))
    if args.verify:
        verify_archive(out/'core.zip', files)
        print(json.dumps({'application_files':len(files),'verified':True,'electron':args.electron}))
        return
    if args.check:
        print(json.dumps({'application_files':len(files),'required_files':len(required),'archive_written':False}))
        return
    # A failed build must not truncate an existing desktop or another staging
    # tree that shares its files. Publish only the completely written archive.
    out.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        path, lock = Path(tmp)/"core.zip", Path(tmp)/"core.sha256"
        with zipfile.ZipFile(path,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=4) as archive:
            for name,source in sorted(files.items()): archive.write(source,name)
        with path.open("rb") as f:
            digest=hashlib.file_digest(f,"sha256").hexdigest()
        lock.write_text(digest+"  core.zip\n")
        path.replace(out/path.name)
        lock.replace(out/lock.name)
    print(f"Packed {len(files)} application files")
if __name__=="__main__": main()
