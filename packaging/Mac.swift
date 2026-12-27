import AppKit
import WebKit
import AVFoundation
import UserNotifications

final class WorkspaceWebView: WKWebView {
    // 顶部 42px 是窗口判定区（与原生 app-region 同语义）：落在非交互元素上即拖动窗口。
    // WKWebView 内部 content view 会吞掉 mouseDown，子类覆写进不了事件路径，
    // 故判定缓存在此、拦截在 Desktop 的本地事件监视器。
    var dragStripRects: [[Double]] = []

    func refreshDragStrip() {
        let js = "(() => { const sel='button,a,input,textarea,select,[role=button],[role=tab],[contenteditable=true],[data-no-drag]'; const out=[]; for (const e of document.querySelectorAll(sel)) { const r=e.getBoundingClientRect(); if (r.top < 42 && r.bottom > 0 && r.width > 0 && r.height > 0) out.push([r.left,r.top,r.right,r.bottom]); } return out; })()"
        evaluateJavaScript(js) { [weak self] value,_ in
            guard let self else { return }
            self.dragStripRects = (value as? [[Double]]) ?? []
        }
    }

    /// 该点是否应接管为窗口拖动：仅顶部判定区（42px）内的非交互元素。
    /// WKWebView 为 flipped 坐标系：convert 结果为 top-origin，与 DOM rect 同向。
    func dragAt(_ point: NSPoint) -> Bool {
        guard point.y < 42, !dragStripRects.isEmpty else { return false }
        return !dragStripRects.contains {
            $0[0] <= point.x && point.x <= $0[2] && $0[1] <= point.y && point.y <= $0[3]
        }
    }
}

final class Desktop: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate {
    var window: NSWindow!
    var view: WKWebView!
    var service: Int32?
    var origin: URL?
    var nativePort: NativePlatformPort!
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
        nativePort=NativePlatformPort(self)
        configuration.userContentController.addScriptMessageHandler(nativePort,contentWorld:.page,name:"natsumNative")
        configuration.userContentController.addUserScript(WKUserScript(
            source:nativePort.bootstrap,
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
        nativePort.observe()
        installDragMonitor()
        window.contentView=view; window.center()
        window.setFrameAutosaveName("NatsumDesktop"); window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        launchDesktop(reload:false)
    }

    // 应用自有运行时监督：服务意外退出即重启并刷新窗口，
    // 「服务未连接」对用户不可见——前后端是同一个应用的整体。
    private var supervising=false
    private func launchDesktop(reload: Bool) {
        let assets=Bundle.main.resourceURL!
        DispatchQueue.global().async { [weak self] in
            guard let self else { return }
            do {
                let child=Process(), pipe=Pipe(), errors=Pipe()
                child.executableURL=assets.appendingPathComponent("python/bin/python3.13")
                child.arguments=["-I","-B",assets.appendingPathComponent("desktop.py").path,"--json"]
                child.standardOutput=pipe; child.standardError=errors
                try child.run(); child.waitUntilExit()
                guard child.terminationStatus == 0 else {
                    let message=String(data:errors.fileHandleForReading.readDataToEndOfFile(),encoding:.utf8) ?? ""
                    throw NSError(domain:"Natsum",code:1,userInfo:[NSLocalizedDescriptionKey:String(message.suffix(1400))])
                }
                let result=try JSONSerialization.jsonObject(with:pipe.fileHandleForReading.readDataToEndOfFile()) as! [String:Any]
                DispatchQueue.main.async {
                    self.service=(result["pid"] as? NSNumber)?.int32Value
                    self.origin=URL(string:result["url"] as! String)
                    if reload { self.view.reload() } else { self.view.load(URLRequest(url:self.origin!)) }
                    self.startSupervision()
                }
            } catch {
                guard !reload else { return }
                DispatchQueue.main.async { let alert=NSAlert(error:error); alert.runModal(); NSApp.terminate(nil) }
            }
        }
    }
    // 本地事件监视器在 WKWebView 内部视图吞事件之前拦截顶部判定区的拖动。
    // performDrag 在本窗口即刻返回不跟手，改手动：down 记起点、dragged 逐帧 setFrameOrigin。
    // 起点必须记屏幕坐标（NSEvent.mouseLocation）：locationInWindow 是窗口相对坐标，
    // 窗口每动一次它自己也在变，逐帧校正会重复计入位移，多帧拖动最终只走一半距离。
    private var dragMonitor: Any?
    private var dragState: (origin: NSPoint, point: NSPoint)?
    /// fullSizeContentView 让 WebView 铺满整窗，主题框的缩放环收不到 mouseDown，
    /// 四边与四角缩放全部失灵。监视器手动接管：down 记起始 frame 与屏幕坐标，
    /// dragged 逐帧 setFrame；入边时切对应缩放光标，WKWebView 的 mouseMoved 会自行还原。
    private var resizeState: (frame: NSRect, point: NSPoint, left: Bool, right: Bool, top: Bool, bottom: Bool)?
    private static let edgeInset: CGFloat = 6
    private static let minFrame = NSSize(width: 900, height: 600)

    private func resizeEdges(at windowPoint: NSPoint, size: NSSize) -> (left: Bool, right: Bool, top: Bool, bottom: Bool)? {
        let e = Self.edgeInset
        let left = windowPoint.x < e
        let right = windowPoint.x > size.width - e
        let bottom = windowPoint.y < e
        let top = windowPoint.y > size.height - e
        if !left && !right && !top && !bottom { return nil }
        return (left, right, top, bottom)
    }

    /// 红绿灯是原生窗口按钮，不在 DOM 判定缓存里；不让行会被拖动判定吞掉 mouseDown，三键全失灵。
    /// convert(_:to: nil) 得到的是窗口基坐标，须与 event.locationInWindow 同空间比较。
    private func trafficLightHit(_ window: NSWindow, windowPoint: NSPoint) -> Bool {
        for kind in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton] {
            guard let button = window.standardWindowButton(kind), let superview = button.superview else { continue }
            let rect = superview.convert(button.frame, to: nil)
            if rect.insetBy(dx: -6, dy: -6).contains(windowPoint) { return true }
        }
        return false
    }
    private func installDragMonitor() {
        dragMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .leftMouseDragged, .leftMouseUp]) { [weak self] event in
            guard let self, let window = self.window, let web = self.view as? WorkspaceWebView else { return event }
            switch event.type {
            case .leftMouseDown:
                let screen = NSEvent.mouseLocation
                let point = web.convert(event.locationInWindow, from: nil)
                guard window.contentView?.frame.contains(point) == true else { return event }
                if trafficLightHit(window, windowPoint: event.locationInWindow) { return event }
                if let edges = resizeEdges(at: event.locationInWindow, size: window.frame.size) {
                    self.resizeState = (window.frame, screen, edges.left, edges.right, edges.top, edges.bottom)
                    if edges.left || edges.right { NSCursor.resizeLeftRight.set() }
                    else if edges.top || edges.bottom { NSCursor.resizeUpDown.set() }
                    return nil
                }
                if web.dragAt(point) {
                    self.dragState = (window.frame.origin, screen)
                    return nil
                }
                return event
            case .leftMouseDragged:
                let screen = NSEvent.mouseLocation
                if let state = self.resizeState {
                    let dx = screen.x - state.point.x
                    let dy = screen.y - state.point.y
                    var frame = state.frame
                    if state.left { frame.origin.x = state.frame.origin.x + dx; frame.size.width = state.frame.width - dx }
                    if state.right { frame.size.width = state.frame.width + dx }
                    // 窗口基坐标 dy 向上为正：顶边（max Y）上移应加高、底边固定；
                    // 底边（min Y）下移（dy 负）应加高且底边跟手，故 origin.y 同步加 dy。
                    if state.top { frame.size.height = state.frame.height + dy }
                    if state.bottom { frame.origin.y = state.frame.origin.y + dy; frame.size.height = state.frame.height - dy }
                    if frame.size.width < Self.minFrame.width {
                        frame.size.width = Self.minFrame.width
                        if state.left { frame.origin.x = state.frame.origin.x + state.frame.width - Self.minFrame.width }
                    }
                    if frame.size.height < Self.minFrame.height {
                        frame.size.height = Self.minFrame.height
                        if state.bottom { frame.origin.y = state.frame.origin.y + state.frame.height - Self.minFrame.height }
                    }
                    window.setFrame(frame, display: true, animate: false)
                    return nil
                }
                guard let state = self.dragState else { return event }
                window.setFrameOrigin(NSPoint(
                    x: state.origin.x + screen.x - state.point.x,
                    y: state.origin.y + screen.y - state.point.y))
                return nil
            case .leftMouseUp:
                guard self.dragState != nil || self.resizeState != nil else { return event }
                self.dragState = nil
                self.resizeState = nil
                return nil
            default:
                return event
            }
        }
    }

    private func startSupervision() {
        guard !supervising else { return }
        supervising=true
        Timer.scheduledTimer(withTimeInterval:5, repeats:true) { [weak self] _ in
            guard let self else { return }
            (self.view as? WorkspaceWebView)?.refreshDragStrip()
            guard let pid=self.service, pid>0 else { return }
            if kill(pid,0) != 0 { self.launchDesktop(reload:true) }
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
        nativePort.publishWindowState()
        DispatchQueue.main.asyncAfter(deadline:.now()+0.5) {
            (webView as? WorkspaceWebView)?.refreshDragStrip()
        }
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

// A bounded AppKit bridge for the existing IPlatformService contract. This is
// available only to the local main document, never a Pocket or external page.
final class NativePlatformPort: NSObject, WKScriptMessageHandlerWithReply, UNUserNotificationCenterDelegate {
    weak var desktop: Desktop?
    var observers=[NSObjectProtocol]()
    let deviceId: String
    var workspacePaths=Set<String>()
    var activeTaskSession:String?
    init(_ owner:Desktop) {
        desktop=owner
        let defaults=UserDefaults.standard
        if let saved=defaults.string(forKey:"NatsumDeviceId") { deviceId=saved }
        else { deviceId=UUID().uuidString; defaults.set(deviceId,forKey:"NatsumDeviceId") }
        super.init()
        UNUserNotificationCenter.current().delegate=self
    }
    var bootstrap:String {
        let id=encode(deviceId)
        return """
        window.__NATSUM_MAC_DESKTOP__=true;
        window.__NATSUM_NATIVE_DEVICE_ID__=\(id);
        window.__NATSUM_NATIVE_PORT__={invoke:(method,args=[])=>window.webkit.messageHandlers.natsumNative.postMessage({method,args})};
        """
    }
    func encode(_ value:Any)->String {
        guard let data=try? JSONSerialization.data(withJSONObject:value,options:[.fragmentsAllowed,.sortedKeys]),let text=String(data:data,encoding:.utf8) else {return "null"}
        return text
    }
    func emit(_ name:String,_ value:Any) {
        desktop?.view?.evaluateJavaScript("window.dispatchEvent(new CustomEvent('natsum:native-event',{detail:\(encode(["name":name,"value":value]))}))",completionHandler:nil)
    }
    func observe() {
        for name in [NSWindow.didResizeNotification,NSWindow.didEnterFullScreenNotification,NSWindow.didExitFullScreenNotification,NSWindow.didMiniaturizeNotification,NSWindow.didDeminiaturizeNotification] {
            observers.append(NotificationCenter.default.addObserver(forName:name,object:desktop?.window,queue:.main){[weak self] note in
                self?.publishWindowState()
                if name == NSWindow.didEnterFullScreenNotification || name == NSWindow.didExitFullScreenNotification { self?.emit("onWindowFullscreenChanged",name == NSWindow.didEnterFullScreenNotification) }
            })
        }
    }
    deinit {for observer in observers {NotificationCenter.default.removeObserver(observer)}}
    func chrome()->[String:Any] {
        ["isMaximized":desktop?.window?.isZoomed ?? false,"isTransforming":false,"macOSMajorVersion":ProcessInfo.processInfo.operatingSystemVersion.majorVersion,"supportsNativeRoundedCorners":true]
    }
    func publishWindowState() {emit("onDesktopWindowChromeStateChanged",chrome());emit("onDesktopZoomLevelChanged",["zoomLevel":zoomLevel()]);emit("onWindowFullscreenChanged",desktop?.window?.styleMask.contains(.fullScreen) ?? false)}
    func zoomLevel()->Double {log(desktop?.view?.pageZoom ?? 1)/log(1.2)}
    func imageData(_ image:NSImage)->String? {
        guard let tiff=image.tiffRepresentation,let bitmap=NSBitmapImageRep(data:tiff),let data=bitmap.representation(using:.png,properties:[:]) else {return nil}
        return "data:image/png;base64,"+data.base64EncodedString()
    }
    func selectedPath(_ value:Any?)->URL? {
        guard let raw=value as? String,raw.hasPrefix("/"),!raw.contains("\0") else {return nil}
        return URL(fileURLWithPath:raw)
    }
    func userNotificationCenter(_ center:UNUserNotificationCenter,didReceive response:UNNotificationResponse,withCompletionHandler completionHandler:@escaping()->Void) {
        if let task=response.notification.request.content.userInfo["taskId"] as? String {
            DispatchQueue.main.async{[weak self] in self?.desktop?.window?.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true);self?.emit("onTaskNotificationClick",task)}
        }
        completionHandler()
    }
    func userContentController(_ controller:WKUserContentController,didReceive message:WKScriptMessage,replyHandler:@escaping(Any?,String?)->Void) {
        guard let owner=desktop,let origin=owner.origin,message.frameInfo.isMainFrame,
              message.frameInfo.securityOrigin.protocol == origin.scheme,
              message.frameInfo.securityOrigin.host == origin.host,
              message.frameInfo.securityOrigin.port == origin.port,
              let request=message.body as? [String:Any],Set(request.keys).isSubset(of:["method","args"]),
              let method=request["method"] as? String,let args=request["args"] as? [Any],args.count<=4 else {
            replyHandler(nil,"无效的本机平台请求");return
        }
        let first=args.first
        let done:(Any)->Void={value in DispatchQueue.main.async{replyHandler(value,nil)}}
        let reject:(String)->Void={message in DispatchQueue.main.async{replyHandler(nil,message)}}
        switch method {
        case "selectDirectory","selectDirectories","selectFile","selectFiles":
            let panel=NSOpenPanel();panel.canChooseDirectories=method.hasPrefix("selectDirector");panel.canChooseFiles = !panel.canChooseDirectories
            panel.allowsMultipleSelection=method=="selectDirectories" || method=="selectFiles"
            panel.beginSheetModal(for:owner.window){response in
                if panel.allowsMultipleSelection {done(response == .OK ? panel.urls.map(\.path):[])}
                else {done(response == .OK ? panel.url?.path as Any? ?? NSNull():NSNull())}
            }
        case "saveFile":
            guard let payload=first as? [String:Any],let encoded=payload["dataBase64"] as? String,encoded.utf8.count<=72*1024*1024,let data=Data(base64Encoded:encoded),data.count<=50*1024*1024,let suggested=payload["suggestedName"] as? String else {reject("无效或过大的另存内容");return}
            let panel=NSSavePanel();panel.nameFieldStringValue=URL(fileURLWithPath:suggested).lastPathComponent
            panel.beginSheetModal(for:owner.window){response in
                guard response == .OK,let url=panel.url else {done(["success":false,"canceled":true]);return}
                do {try data.write(to:url,options:.atomic);done(["success":true,"path":url.path])} catch {reject("文件保存失败："+error.localizedDescription)}
            }
        case "printPageToPdf":
            owner.view.createPDF(configuration:WKPDFConfiguration()){result in
                switch result {case .success(let data):done(["success":true,"dataBase64":data.base64EncodedString()]);case .failure:done(["success":false,"error":"print_failed"])}
            }
        case "captureWindowScreenshot":
            owner.view.takeSnapshot(with:WKSnapshotConfiguration()){[weak self] image,error in
                guard let image=image,let uri=self?.imageData(image),let data=Data(base64Encoded:String(uri.dropFirst("data:image/png;base64,".count))) else {reject("无法截取本窗口");return}
                done(["dataBase64":data.base64EncodedString(),"filename":"Natsum-window.png","contentType":"image/png","size":data.count])
            }
        case "getDesktopWindowChromeState":done(chrome())
        case "getDesktopZoomLevel":done(["zoomLevel":zoomLevel()])
        case "getSystemLanguageTag":done(Locale.preferredLanguages.first as Any? ?? NSNull())
        case "getSystemLocale":done(Locale.preferredLanguages.first ?? "en-US")
        case "getApplicationIcon":
            var identifiers=[String]()
            if let id=first as? String {identifiers=[id]}
            if let payload=first as? [String:Any],let locators=payload["locators"] as? [[String:Any]] {identifiers=locators.filter{$0["kind"] as? String == "darwin-bundle-id"}.compactMap{$0["value"] as? String}}
            for identifier in identifiers {if let url=NSWorkspace.shared.urlForApplication(withBundleIdentifier:identifier),let icon=imageData(NSWorkspace.shared.icon(forFile:url.path)) {done(["iconDataUrl":icon]);return}}
            done(NSNull())
        case "getInstalledEditors":
            let candidates=[("vscode","Visual Studio Code","com.microsoft.VSCode"),("vscode-insiders","Visual Studio Code Insiders","com.microsoft.VSCodeInsiders"),("zed","Zed","dev.zed.Zed"),("cursor","Cursor","com.todesktop.230313mzl4w4u92"),("terminal","Terminal","com.apple.Terminal")]
            done(candidates.compactMap{(id,name,bundle)->[String:Any]? in
                guard let url=NSWorkspace.shared.urlForApplication(withBundleIdentifier:bundle),let icon=imageData(NSWorkspace.shared.icon(forFile:url.path)) else {return nil}
                return ["id":id,"name":name,"iconDataUrl":icon]
            })
        case "getFileApplications":
            guard let target=first as? [String:Any],target["remoteTarget"]==nil,let file=selectedPath(target["path"]) else {reject("只支持本机文件应用");return}
            let preferred=NSWorkspace.shared.urlForApplication(toOpen:file)
            done(NSWorkspace.shared.urlsForApplications(toOpen:file).compactMap{url->[String:Any]? in
                guard let id=Bundle(url:url)?.bundleIdentifier else {return nil}
                return ["id":id,"name":FileManager.default.displayName(atPath:url.path),"isDefault":url==preferred,"iconDataUrl":imageData(NSWorkspace.shared.icon(forFile:url.path)) as Any? ?? NSNull()]
            })
        case "openFileWithApplication","openInEditor":
            guard args.count>=2,let id=first as? String else {reject("缺少应用标识");return}
            let target=method=="openFileWithApplication" ? args[1] as? [String:Any]:["path":args[1]]
            guard let target=target,target["remoteTarget"]==nil,let file=selectedPath(target["path"]) else {reject("只支持本机文件");return}
            if args.count>2,let options=args[2] as? [String:Any],options["remoteTarget"] != nil {reject("本机桥不支持远程编辑器目标");return}
            let editors=["vscode":"com.microsoft.VSCode","vscode-insiders":"com.microsoft.VSCodeInsiders","zed":"dev.zed.Zed","cursor":"com.todesktop.230313mzl4w4u92","terminal":"com.apple.Terminal"]
            guard let application=NSWorkspace.shared.urlForApplication(withBundleIdentifier:editors[id] ?? id) else {done(["success":false,"error":"application_not_found"]);return}
            NSWorkspace.shared.open([file],withApplicationAt:application,configuration:NSWorkspace.OpenConfiguration()){_,error in
                if error == nil {done(["success":true])} else {done(["success":false,"error":"application_open_failed"])}
            }
        case "openInFileManager","openExternalFile":
            guard let file=selectedPath(first) else {reject("无效的文件路径");return}
            if method=="openInFileManager" {NSWorkspace.shared.activateFileViewerSelecting([file]);done(["success":true])}
            else {done(["success":NSWorkspace.shared.open(file)])}
        case "openExternal":
            guard let raw=first as? String,let url=URL(string:raw),["http","https"].contains(url.scheme ?? ""),url.user==nil,url.password==nil else {reject("只支持无凭据的HTTP链接");return}
            done(["success":NSWorkspace.shared.open(url)])
        case "setTitleBarTheme":
            guard let theme=first as? String,["dark","light","system"].contains(theme) else {reject("无效的窗口主题");return}
            owner.window.appearance=theme=="system" ? nil:NSAppearance(named:theme=="dark" ? .darkAqua:.aqua);done(NSNull())
        case "setApplicationLocale":
            guard let locale=first as? String,["zh-CN","en-US","ja-JP","ko-KR","es-ES","pt-BR","ru-RU","id-ID","hi-IN","tr-TR"].contains(locale) else {reject("无效的界面语言");return}
            UserDefaults.standard.set(locale,forKey:"NatsumApplicationLocale");emit("onApplicationLocaleChanged",locale);done(NSNull())
        case "microphone.ensureAccess":
            guard Bundle.main.object(forInfoDictionaryKey:"NSMicrophoneUsageDescription") != nil else {reject("当前应用包没有声明麦克风权限用途");return}
            AVCaptureDevice.requestAccess(for:.audio){granted in DispatchQueue.main.async{done(granted ? "granted":"denied")}}
        case "microphone.resetAccess":
            guard let identifier=Bundle.main.bundleIdentifier,Bundle.main.object(forInfoDictionaryKey:"NSMicrophoneUsageDescription") != nil else {done("failed");return}
            DispatchQueue.global().async {
                let process=Process();process.executableURL=URL(fileURLWithPath:"/usr/bin/tccutil");process.arguments=["reset","Microphone",identifier]
                process.standardOutput=FileHandle.nullDevice;process.standardError=FileHandle.nullDevice
                do {try process.run();process.waitUntilExit()} catch {DispatchQueue.main.async{done("failed")};return}
                guard process.terminationStatus==0 else {DispatchQueue.main.async{done("failed")};return}
                AVCaptureDevice.requestAccess(for:.audio){granted in DispatchQueue.main.async{done(granted ? "granted":AVCaptureDevice.authorizationStatus(for:.audio) == .denied ? "restart-required":"denied")}}
            }
        case "showTaskNotification":
            guard let payload=first as? [String:Any],let task=payload["taskId"] as? String,task.count<=256,let title=payload["title"] as? String,title.count<=512,let body=payload["body"] as? String,body.count<=4096 else {reject("无效的任务通知");return}
            let center=UNUserNotificationCenter.current()
            center.requestAuthorization(options:[.alert,.sound]){granted,error in
                guard granted,error==nil else {DispatchQueue.main.async{reject("系统通知未授权")};return}
                let content=UNMutableNotificationContent();content.title=title;content.body=body;content.userInfo=["taskId":task]
                center.add(UNNotificationRequest(identifier:UUID().uuidString,content:content,trigger:nil)){error in
                    DispatchQueue.main.async{if error==nil{done(NSNull())}else{reject("系统通知发送失败")}}
                }
            }
        case "syncWindowTabs":
            guard let paths=first as? [String],paths.count<=256,paths.allSatisfy({$0.hasPrefix("/") && !$0.contains("\0")}) else {reject("无效的工作区标签");return}
            workspacePaths=Set(paths);done(NSNull())
        case "syncActiveTaskSession":
            guard first is NSNull || first is String else {reject("无效的活动会话");return}
            activeTaskSession=first as? String;done(NSNull())
        case "activateOrSetWorkspace":
            guard let path=first as? String else {reject("无效的工作区");return}
            let activated=workspacePaths.contains(path)
            if activated {owner.window.makeKeyAndOrderFront(nil);NSApp.activate(ignoringOtherApps:true);emit("onFocusTab",path)}
            done(["activated":activated])
        case "microphone.openSettings":
            guard let target=first as? String,["privacy","sound"].contains(target),let url=URL(string:target=="privacy" ? "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone":"x-apple.systempreferences:com.apple.preference.sound?input") else {reject("无效的设置目标");return}
            done(NSWorkspace.shared.open(url))
        case "executeDesktopCommand":
            guard let command=first as? String else {reject("无效的桌面命令");return}
            switch command {
            case "newTask":emit("onNewTask",NSNull())
            case "openWorkspace":emit("onOpenWorkspace",NSNull())
            case "closeActiveContext":emit("onCloseActiveContextRequest",NSNull())
            case "closeWindow":owner.window.close()
            case "minimizeWindow":owner.window.miniaturize(nil)
            case "toggleMaximizeWindow":owner.window.zoom(nil)
            case "toggleFullScreen":owner.window.toggleFullScreen(nil)
            case "resetWindowSize":owner.window.setContentSize(NSSize(width:1280,height:830))
            case "resetZoom","zoomIn","zoomOut":
                let next=command=="resetZoom" ? 0:zoomLevel()+(command=="zoomIn" ? 1:-1)
                owner.view.pageZoom=pow(1.2,max(-5,min(5,next)));publishWindowState()
            case "showAbout":NSApp.orderFrontStandardAboutPanel(nil)
            default:reject("此桌面命令没有在Natsum接入："+command);return
            }
            done(NSNull())
        case "notifyRendererReady":publishWindowState();done(NSNull())
        case "syncWindowUnreadCount":
            guard let value=first as? Int,value>=0,value<1000000 else {reject("无效的未读数");return}
            NSApp.dockTile.badgeLabel=value==0 ? nil:String(value);done(NSNull())
        default:reject("此本机平台能力未接入："+method)
        }
    }
}

let app=NSApplication.shared
let desktop=Desktop()
app.setActivationPolicy(.regular)
app.delegate=desktop
app.run()
