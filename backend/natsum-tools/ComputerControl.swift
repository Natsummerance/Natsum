// One operation per process. The desktop service owns the transport and
// permission checks. No Apple Events, clipboard writes or listener.
import AppKit
import ApplicationServices
import CryptoKit
import ScreenCaptureKit

typealias Object = [String:Any]
struct Failure: Error {
    let message: String
    init(_ message: String) { self.message = message }
}

func currentDisplay() throws -> (id: CGDirectDisplayID, bounds: CGRect, width: Int, height: Int) {
    let id = CGMainDisplayID()
    guard let mode = CGDisplayCopyDisplayMode(id) else { throw Failure("请连接显示器") }
    return (id, CGDisplayBounds(id), mode.pixelWidth, mode.pixelHeight)
}

func screenshot() async throws -> Object {
    guard CGPreflightScreenCaptureAccess() else { throw Failure("请允许屏幕录制") }
    let display = try currentDisplay()
    let image: CGImage
    if #available(macOS 14.0, *) {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let main = content.displays.first(where: { $0.displayID == display.id }) else {
            throw Failure("找不到主显示器")
        }
        let config = SCStreamConfiguration()
        config.width = display.width
        config.height = display.height
        config.showsCursor = true
        image = try await SCScreenshotManager.captureImage(
            contentFilter: SCContentFilter(display: main, excludingWindows: []), configuration: config)
    } else {
        // Minimum desktop deployment is 13.5. SCScreenshotManager requires 14.
        guard let frame = CGDisplayCreateImage(display.id) else { throw Failure("未取得屏幕图像") }
        image = frame
    }
    guard let png = NSBitmapImageRep(cgImage: image).representation(using:.png, properties:[:]) else {
        throw Failure("截图编码失败")
    }
    return ["image":png.base64EncodedString(), "pixelSize":["width":image.width, "height":image.height],
            "scale":Double(image.width)/display.bounds.width]
}

func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
}

func label(_ element: AXUIElement, _ name: String) -> String {
    guard let text = attribute(element, name) as? String else { return "" }
    return String(text.prefix(240))
}

func frame(_ element: AXUIElement) -> CGRect {
    var position = CGPoint.zero, size = CGSize.zero
    if let origin = attribute(element, kAXPositionAttribute), CFGetTypeID(origin) == AXValueGetTypeID() {
        AXValueGetValue(origin as! AXValue, .cgPoint, &position)
    }
    if let dims = attribute(element, kAXSizeAttribute), CFGetTypeID(dims) == AXValueGetTypeID() {
        AXValueGetValue(dims as! AXValue, .cgSize, &size)
    }
    return CGRect(origin:position,size:size)
}

func application(_ name: String?) throws -> NSRunningApplication {
    let workspace = NSWorkspace.shared
    guard let target = name, !target.isEmpty, target != "frontmost" else {
        guard let front = workspace.frontmostApplication else { throw Failure("请切到目标窗口") }
        return front
    }
    let matches = workspace.runningApplications.filter {
        [$0.localizedName,$0.bundleIdentifier,$0.executableURL?.lastPathComponent].compactMap { $0 }.contains {
            $0.caseInsensitiveCompare(target) == .orderedSame
        }
    }
    if let active = matches.first(where:{ $0.isActive }) { return active }
    guard matches.count == 1 else { throw Failure("请先打开目标应用，或切到目标窗口") }
    return matches[0]
}

func controls(_ name:String, _ args:Object) throws -> Object {
    let app = try application(args["app"] as? String)
    let process = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(process, 1.4)
    var elements:[AXUIElement] = [], rows:[Object] = []
    var visited = Set<CFHashCode>()
    let limit = ProcessInfo.processInfo.systemUptime + 12
    func walk(_ el:AXUIElement,_ depth:Int) {
        if depth > 18 || rows.count >= 400 || visited.count >= 900 ||
            ProcessInfo.processInfo.systemUptime > limit || !visited.insert(CFHash(el)).inserted { return }
        let role = label(el,kAXRoleAttribute)
        let subrole = label(el,kAXSubroleAttribute)
        if subrole == "AXSecureTextField" || role == "AXSecureTextField" ||
            (attribute(el,"AXProtectedContent") as? Bool) == true { return }
        let rect = frame(el)
        let key = label(el,"AXIdentifier"), title = label(el,kAXTitleAttribute)
        let desc = label(el,kAXDescriptionAttribute)
        if !role.isEmpty && (!rect.isEmpty || !title.isEmpty || !desc.isEmpty) {
            let signature = [String(app.processIdentifier),String(CFHash(el)),key,role,title,desc,
                             NSStringFromRect(rect)].joined(separator:"\u{0}")
            let digest = SHA256.hash(data:Data(signature.utf8)).map { String(format:"%02x",$0) }.joined()
            var row:Object = ["i":elements.count,"role":role,"title":title,"desc":desc,"identifier":key,
                                "x":rect.origin.x,"y":rect.origin.y,"w":rect.width,"h":rect.height,
                                "enabled":attribute(el,kAXEnabledAttribute) as? Bool ?? true,"_state":digest]
            if ["AXStaticText","AXCheckBox","AXSlider","AXRadioButton","AXPopUpButton"].contains(role) {
                if let number = attribute(el,kAXValueAttribute) as? NSNumber { row["value"]=number }
                else { row["value"] = label(el,kAXValueAttribute) }
            }
            rows.append(row)
            elements.append(el)
        }
        if let children = attribute(el,kAXChildrenAttribute) as? [AXUIElement] {
            for child in children.prefix(500) { walk(child,depth+1) }
        }
    }
    if let windows = attribute(process,kAXWindowsAttribute) as? [AXUIElement] {
        for window in windows.prefix(12) where attribute(window,kAXMinimizedAttribute) as? Bool != true {
            walk(window,0)
        }
    }
    if elements.isEmpty { throw Failure("未找到可用窗口，请检查辅助功能权限") }
    if name == "computer_elements" {
        return ["app":app.localizedName ?? "frontmost","elements":rows]
    }
    guard let id = args["id"] as? Int, rows.indices.contains(id),
          let expected = args["expected"] as? String, rows[id]["_state"] as? String == expected else {
        throw Failure("目标已变化，请重新读取控件")
    }
    guard rows[id]["enabled"] as? Bool == true else { throw Failure("控件不可用") }
    let target = elements[id]
    if name == "computer_set_value" {
        guard let value = args["value"] as? String,
              AXUIElementSetAttributeValue(target,kAXValueAttribute as CFString,value as CFString) == .success else {
            throw Failure("此控件不支持填写，请先聚焦再输入")
        }
    } else {
        let result = AXUIElementPerformAction(target,kAXPressAction as CFString)
        if result == .actionUnsupported {
            let rect = frame(target), center = CGPoint(x:rect.midX,y:rect.midY)
            var hit: AXUIElement?
            guard app.isActive, !rect.isEmpty, AXUIElementCopyElementAtPosition(
                AXUIElementCreateSystemWide(), Float(center.x), Float(center.y), &hit) == .success,
                let hit, CFEqual(hit,target) else { throw Failure("控件不可点击或被遮挡") }
            try click(center, "left", 1)
        } else if result != .success { throw Failure("控件操作未完成，请重新读取") }
    }
    return ["ok":true]
}

func post(_ event: CGEvent?) throws {
    guard let event else { throw Failure("无法创建输入事件") }
    event.post(tap:.cghidEventTap)
}

func point(_ args:Object, _ x:String="x", _ y:String="y") throws -> CGPoint {
    let scope = try currentDisplay()
    guard let a = args[x] as? Double, let b = args[y] as? Double, a >= 0, b >= 0,
          a < Double(scope.width), b < Double(scope.height) else { throw Failure("坐标超出截图范围") }
    return CGPoint(x:scope.bounds.minX + a * scope.bounds.width / Double(scope.width),
                   y:scope.bounds.minY + b * scope.bounds.height / Double(scope.height))
}

func click(_ pt:CGPoint,_ name:String,_ count:Int) throws {
    let button:CGMouseButton = name == "right" ? .right : name == "middle" ? .center : .left
    let down:CGEventType = button == .right ? .rightMouseDown : button == .center ? .otherMouseDown : .leftMouseDown
    let up:CGEventType = button == .right ? .rightMouseUp : button == .center ? .otherMouseUp : .leftMouseUp
    guard (1...4).contains(count) else { throw Failure("点击次数无效") }
    for n in 1...count {
        for kind in [down,up] {
            let event = CGEvent(mouseEventSource:nil,mouseType:kind,mouseCursorPosition:pt,mouseButton:button)
            event?.setIntegerValueField(.mouseEventClickState,value:Int64(n))
            try post(event)
        }
    }
}

func pointer(_ name:String, _ args:Object) throws {
    let position = try name=="computer_scroll" && args["x"]==nil ? CGEvent(source:nil)?.location ?? .zero : point(args)
    if name == "computer_click" {
        try click(position,args["button"] as? String ?? "left",args["clickCount"] as? Int ?? 1)
    } else if name == "computer_scroll" {
        let direction = args["direction"] as? String ?? "down"
        let n = Int32(args["amount"] as? Int ?? 3)
        let event = CGEvent(scrollWheelEvent2Source:nil, units:.line, wheelCount:2,
                            wheel1:direction=="up" ? n : direction=="down" ? -n : 0,
                            wheel2:direction=="left" ? n : direction=="right" ? -n : 0, wheel3:0)
        event?.location=position
        try post(event)
    } else if name == "computer_drag" {
        let target = try point(args,"toX","toY")
        try post(CGEvent(mouseEventSource:nil,mouseType:.leftMouseDown,mouseCursorPosition:position,mouseButton:.left))
        defer { try? post(CGEvent(mouseEventSource:nil,mouseType:.leftMouseUp,mouseCursorPosition:target,mouseButton:.left)) }
        for n in 1...20 {
            let location=CGPoint(x:position.x + (target.x-position.x)*CGFloat(n)/20,
                                 y:position.y + (target.y-position.y)*CGFloat(n)/20)
            try post(CGEvent(mouseEventSource:nil,mouseType:.leftMouseDragged,mouseCursorPosition:location,mouseButton:.left))
            usleep(14000)
        }
    } else {
        try post(CGEvent(mouseEventSource:nil,mouseType:.mouseMoved,mouseCursorPosition:position,mouseButton:.left))
    }
}

private let keyCodes:[String:CGKeyCode] = [
    "a":0,"s":1,"d":2,"f":3,"h":4,"g":5,"z":6,"x":7,"c":8,"v":9,"b":11,"q":12,"w":13,"e":14,"r":15,
    "y":16,"t":17,"1":18,"2":19,"3":20,"4":21,"6":22,"5":23,"=":24,"9":25,"7":26,"-":27,"8":28,"0":29,
    "]":30,"o":31,"u":32,"[":33,"i":34,"p":35,"return":36,"enter":36,"l":37,"j":38,"'":39,"k":40,
    ";":41,"\\":42,",":43,"/":44,"n":45,"m":46,".":47,"tab":48,"space":49,"\u{60}":50,"backspace":51,
    "escape":53,"esc":53,"delete":117,"insert":114,"home":115,"end":119,"pageup":116,"pagedown":121,
    "left":123,"right":124,"down":125,"up":126,"f1":122,"f2":120,"f3":99,"f4":118,"f5":96,"f6":97,
    "f7":98,"f8":100,"f9":101,"f10":109,"f11":103,"f12":111
]
private let modifiers:[String:CGEventFlags] = [
    "cmd":.maskCommand,"command":.maskCommand,"meta":.maskCommand,"alt":.maskAlternate,"option":.maskAlternate,
    "shift":.maskShift,"ctrl":.maskControl,"control":.maskControl,"fn":.maskSecondaryFn
]

func keyboard(_ args:Object) throws {
    if let text = args["text"] as? String, !text.isEmpty {
        var chunk:[UniChar]=[]
        func flush() throws {
            if chunk.isEmpty { return }
            let event=CGEvent(keyboardEventSource:nil,virtualKey:0,keyDown:true)
            event?.flags=[]
            chunk.withUnsafeBufferPointer {
                event?.keyboardSetUnicodeString(stringLength:$0.count,unicodeString:$0.baseAddress!)
            }
            try post(event)
            try post(CGEvent(keyboardEventSource:nil,virtualKey:0,keyDown:false))
            chunk.removeAll(keepingCapacity:true)
            usleep(4000)
        }
        // Keep surrogate pairs together inside Quartz's 20-unit event limit.
        for scalar in text.unicodeScalars {
            if chunk.count + scalar.utf16.count > 20 { try flush() }
            chunk.append(contentsOf:scalar.utf16)
        }
        try flush()
        return
    }
    let keys = (args["key"] as? String ?? "").lowercased().components(separatedBy:"+").map {
        $0.trimmingCharacters(in:.whitespaces)
    }
    guard let last=keys.last, let code=keyCodes[last] else { throw Failure("按键无效") }
    var flags:CGEventFlags = []
    for part in keys.dropLast() {
        guard let option=modifiers[part] else { throw Failure("组合键无效") }
        flags.insert(option)
    }
    for down in [true,false] {
        let event=CGEvent(keyboardEventSource:nil,virtualKey:code,keyDown:down)
        event?.flags=flags
        try post(event)
    }
}

@main struct ComputerControl {
    @MainActor static func main() async {
        let result:Object
        do {
            let input=FileHandle.standardInput.readDataToEndOfFile()
            guard input.count <= 1024*1024, let request = try JSONSerialization.jsonObject(with:input) as? Object,
                let name=request["name"] as? String, let args=request["arguments"] as? Object else {
                throw Failure("操作参数无效")
            }
            if name=="computer_screenshot" { result=try await screenshot() }
            else {
                guard AXIsProcessTrusted() else { throw Failure("请在系统设置中允许辅助功能") }
                switch name {
                case "computer_elements","computer_set_value","computer_click_element":result=try controls(name,args)
                case "computer_key","computer_type":try keyboard(args);result=["ok":true]
                case "computer_click","computer_move","computer_scroll","computer_drag":
                    try pointer(name,args);result=["ok":true]
                default:throw Failure("不支持此操作")
                }
            }
        } catch let error as Failure {
            result=["error":error.message]
        } catch {
            result=["error":"请检查系统权限和目标窗口"]
        }
        guard let data=try? JSONSerialization.data(withJSONObject:result) else { exit(1) }
        FileHandle.standardOutput.write(data)
    }
}
