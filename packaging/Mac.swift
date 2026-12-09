import AppKit
import WebKit

final class WorkspaceWebView: WKWebView {
    override func mouseDown(with event: NSEvent) {
        let point = convert(event.locationInWindow, from:nil)
        guard point.y > bounds.height - 42 else { super.mouseDown(with:event); return }
        evaluateJavaScript("(() => { const e=document.elementFromPoint(\(point.x),\(bounds.height-point.y)); return !!e && !e.closest('button,a,input,textarea,select,[role=button],[role=tab],[contenteditable=true],[data-no-drag]'); })()") { [weak self] draggable,_ in
            if draggable as? Bool == true { self?.window?.performDrag(with:event) }
        }
        super.mouseDown(with:event)
    }
}

final class Desktop: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate {
    var window: NSWindow!
    var view: WKWebView!
    var service: Int32?
    var origin: URL?
    let check = CommandLine.arguments.contains("--check-window")

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "退出 Natsum", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let item = NSMenuItem()
        item.submenu = appMenu
        menu.addItem(item)
        let edit = NSMenu(title: "编辑")
        for (label, action, key) in [("撤销","undo:","z"),("剪切","cut:","x"),("复制","copy:","c"),("粘贴","paste:","v"),("全选","selectAll:","a")] {
            edit.addItem(withTitle: label, action: Selector(action), keyEquivalent: key)
        }
        let editItem=NSMenuItem(); editItem.submenu=edit; menu.addItem(editItem)
        NSApp.mainMenu=menu
        NSApp.applicationIconImage=NSImage(contentsOf:Bundle.main.resourceURL!.appendingPathComponent("Natsum.icns"))
        let configuration = WKWebViewConfiguration()
        configuration.userContentController.addUserScript(WKUserScript(
            source:"window.__NATSUM_MAC_DESKTOP__=true;",
            injectionTime:.atDocumentStart,forMainFrameOnly:true))
        view=WorkspaceWebView(frame:.zero,configuration:configuration)
        view.underPageBackgroundColor=NSColor(calibratedWhite:0.08,alpha:1)
        view.uiDelegate=self; view.navigationDelegate=self
        window=NSWindow(contentRect:NSMakeRect(0,0,1280,830),styleMask:[.titled,.closable,.miniaturizable,.resizable,.fullSizeContentView],backing:.buffered,defer:false)
        window.title="Natsum"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isMovableByWindowBackground = false
        window.toolbarStyle = .unified
        window.backgroundColor = NSColor(calibratedWhite:0.08,alpha:1)
        window.contentView=view; window.center()
        window.setFrameAutosaveName("NatsumDesktop"); window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        let assets=Bundle.main.resourceURL!
        DispatchQueue.global().async {
            do {
                let child=Process(), pipe=Pipe(), errors=Pipe()
                child.executableURL=assets.appendingPathComponent("python/bin/python3.13")
                child.arguments=["-I",assets.appendingPathComponent("desktop.py").path,"--json"]
                child.standardOutput=pipe; child.standardError=errors
                try child.run(); child.waitUntilExit()
                guard child.terminationStatus == 0 else {
                    let message=String(data:errors.fileHandleForReading.readDataToEndOfFile(),encoding:.utf8) ?? ""
                    throw NSError(domain:"Natsum",code:1,userInfo:[NSLocalizedDescriptionKey:String(message.suffix(1400))])
                }
                let result=try JSONSerialization.jsonObject(with:pipe.fileHandleForReading.readDataToEndOfFile()) as! [String:Any]
                DispatchQueue.main.async {
                    if result["owner"] as? Bool == true { self.service=(result["pid"] as? NSNumber)?.int32Value }
                    self.origin=URL(string:result["url"] as! String)
                    self.view.load(URLRequest(url:self.origin!))
                }
            } catch { DispatchQueue.main.async { let alert=NSAlert(error:error); alert.runModal(); NSApp.terminate(nil) } }
        }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool { true }
    func applicationWillTerminate(_ notification:Notification) { if let pid=service { kill(pid,SIGTERM) } }
    func webView(_ webView:WKWebView, decidePolicyFor action:WKNavigationAction, decisionHandler:@escaping(WKNavigationActionPolicy)->Void) {
        guard let u=action.request.url else {decisionHandler(.cancel);return}
        if action.shouldPerformDownload {decisionHandler(.download);return}
        if ["about","blob","data"].contains(u.scheme ?? "") || (u.host==origin?.host && u.port==origin?.port && u.scheme=="http") {decisionHandler(.allow);return}
        if action.navigationType == .linkActivated && ["https","http"].contains(u.scheme ?? "") {NSWorkspace.shared.open(u)}
        decisionHandler(.cancel)
    }
    func webView(_ webView:WKWebView,navigationAction:WKNavigationAction,didBecome download:WKDownload) { download.delegate=self }
    func download(_ download:WKDownload,decideDestinationUsing response:URLResponse,suggestedFilename:String,completionHandler:@escaping(URL?)->Void) {
        let p=NSSavePanel();p.nameFieldStringValue=suggestedFilename;p.beginSheetModal(for:window){r in completionHandler(r == .OK ? p.url : nil)}
    }
    func webView(_ webView:WKWebView,runOpenPanelWith parameters:WKOpenPanelParameters,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping([URL]?)->Void) {
        let p=NSOpenPanel();p.allowsMultipleSelection=parameters.allowsMultipleSelection;p.canChooseDirectories=parameters.allowsDirectories
        p.beginSheetModal(for:window){r in completionHandler(r == .OK ? p.urls : nil)}
    }
    func webView(_ webView:WKWebView,runJavaScriptConfirmPanelWithMessage message:String,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping(Bool)->Void) {
        let p=NSAlert();p.messageText=message;p.addButton(withTitle:"确认");p.addButton(withTitle:"取消")
        p.beginSheetModal(for:window){r in completionHandler(r == .alertFirstButtonReturn)}
    }
    func webView(_ webView:WKWebView,didFinish navigation:WKNavigation!) {
        if check { inspect(20) }
    }
    func inspect(_ tries:Int) {
        view.evaluateJavaScript("!!document.querySelector('[data-testid=sidebar]') && !!document.querySelector('[contenteditable=true]')"){result,_ in
            if result as? Bool == true {
                let dir=FileManager.default.urls(for:.applicationSupportDirectory,in:.userDomainMask)[0].appendingPathComponent("Natsum")
                try? "ready".write(to:dir.appendingPathComponent("window-check"),atomically:true,encoding:.utf8)
            } else if tries>0 { DispatchQueue.main.asyncAfter(deadline:.now()+0.5){ self.inspect(tries-1) } }
        }
    }
}
let app=NSApplication.shared
let desktop=Desktop()
app.setActivationPolicy(.regular)
app.delegate=desktop
app.run()
