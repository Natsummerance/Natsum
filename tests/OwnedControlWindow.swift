// Compile as NatsumOwnedControl for the isolated macOS accessibility test.
import AppKit
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let window = NSWindow(contentRect:NSRect(x:18, y:18, width:300, height:87),
                      styleMask:[.titled],backing:.buffered,defer:false)
window.title = "Natsum • UI test"
let field = NSTextField(frame:NSRect(x:15, y:46,width:265,height:26))
field.setAccessibilityIdentifier("owned-field")
let button = NSButton(frame:NSRect(x:160, y:6,width:120,height:34))
button.setAccessibilityIdentifier("owned-submit")
button.title = "Submit"
let hidden = NSSecureTextField(frame:NSRect(x:13,y:9,width:135,height:24))
hidden.stringValue="NEVER_OUTPUT_017"
final class Receiver: NSObject {
    @MainActor @objc func submit(_ sender:Any?) {
        let ok=field.stringValue=="本地索引 π"
        FileHandle.standardOutput.write(Data((ok ? "passed\n" : "failed\n").utf8))
    }
}
let receiver=Receiver()
button.target=receiver
button.action = #selector(Receiver.submit(_:))
window.contentView?.addSubview(field)
window.contentView?.addSubview(button)
window.contentView?.addSubview(hidden)
window.orderFrontRegardless()
FileHandle.standardOutput.write(Data("ready\n".utf8))
Timer.scheduledTimer(withTimeInterval:35,repeats:false) { _ in NSApplication.shared.terminate(nil) }
app.run()
