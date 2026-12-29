// A native dialog launcher; the helper owns all payload and replacement rules.
import AppKit
import Foundation

let title = "Install Dutchman Export"
let arguments = CommandLine.arguments
// CI calls this same entry point on the mounted image, without dialogs.
let testing = arguments.count == 3 && arguments[1] == "--app-dir"
let app = NSApplication.shared
if !testing {
    app.setActivationPolicy(.regular)
    app.activate(ignoringOtherApps: true)
}

func dialog(_ message: String, error: Bool = false) {
    let alert = NSAlert()
    alert.messageText = title
    alert.informativeText = message
    alert.alertStyle = error ? .critical : .informational
    alert.addButton(withTitle: "OK")
    alert.runModal()
}

func install() throws -> String {
    let addins: URL
    if testing {
        addins = URL(fileURLWithPath: arguments[2], isDirectory: true)
    } else {
        let api = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Autodesk/Autodesk Fusion 360/API", isDirectory: true)
        var directory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: api.path, isDirectory: &directory), directory.boolValue else {
            throw NSError(domain: title, code: 1, userInfo: [NSLocalizedDescriptionKey:
                "Fusion's add-in folder was not found. Start Fusion once, then run this installer again."])
        }
        addins = api.appendingPathComponent("AddIns", isDirectory: true)
        if NSWorkspace.shared.runningApplications.contains(where: { $0.bundleIdentifier == "com.autodesk.fusion360" }) {
            let alert = NSAlert()
            alert.messageText = "Fusion is running"
            alert.informativeText = "You can continue, but replacing an add-in in use may fail. Continue without closing Fusion?"
            alert.addButton(withTitle: "Continue").keyEquivalent = ""
            alert.addButton(withTitle: "Cancel").keyEquivalent = "\r"  // Return doesn't go on
            if alert.runModal() != .alertFirstButtonReturn { exit(0) }
        }
    }
    let helper = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/dutchman-export-fusion")
    guard FileManager.default.isExecutableFile(atPath: helper.path) else {
        throw NSError(domain: title, code: 2, userInfo: [NSLocalizedDescriptionKey:
            "The installer is incomplete. Download the disk image again."])
    }
    // A file holds diagnostics so a full pipe can never block the child.
    let log = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    guard FileManager.default.createFile(atPath: log.path, contents: nil) else {
        throw NSError(domain: title, code: 3, userInfo: [NSLocalizedDescriptionKey: "The installer could not create a temporary log."])
    }
    defer { try? FileManager.default.removeItem(at: log) }
    let output = try FileHandle(forWritingTo: log)
    defer { try? output.close() }
    let task = Process()
    task.executableURL = helper
    task.arguments = ["install-addin", "--app-dir", addins.path, "--json"]
    task.standardOutput = output
    task.standardError = output
    try task.run()
    task.waitUntilExit()
    let result = try String(contentsOf: log, encoding: .utf8)
    guard task.terminationReason == .exit && task.terminationStatus == 0 else {
        throw NSError(domain: title, code: Int(task.terminationStatus), userInfo: [NSLocalizedDescriptionKey:
            "The add-in could not be installed. Check folder permissions and try again.\n\n" + result])
    }
    return result
}

do {
    let result = try install()
    if testing {
        print(result, terminator: "")
    } else {
        dialog("The add-in is installed. Start Fusion again, then choose Utilities > Add-Ins > Export to SolidCraft...\n\nNot there? Open Scripts and Add-Ins in the same menu, select DutchmanExport, and turn on Run.")
    }
} catch {
    if testing {
        FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
    } else {
        dialog(error.localizedDescription, error: true)
    }
    exit(1)
}
