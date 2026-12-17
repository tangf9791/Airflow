import AppKit
import ApplicationServices
import CoreGraphics
import Foundation
import Network

struct CompanionConfig: Codable {
    var host: String
    var backupHost: String?
    var port: UInt16
    var token: String
}

struct DiscoveredPC: Equatable {
    var name: String
    var ip: String?
    var host: String?
    var port: UInt16
}

enum DisplayChoice: Equatable {
    case auto
    case main
    case specific(CGDirectDisplayID)
}

final class AirseamCompanionApp: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem!
    private var statusMenuItem: NSMenuItem!
    private var detailMenuItem: NSMenuItem!
    private var discoveredMenu: NSMenu!
    private var displayMenu: NSMenu!
    private var accessMenuItem: NSMenuItem!
    private var loginMenuItem: NSMenuItem!

    private var config = CompanionConfig(host: "127.0.0.1", backupHost: nil, port: 24810, token: "")
    private var connection: NWConnection?
    private var browser: NWBrowser?
    private var airplayBrowser: NWBrowser?
    private let netQueue = DispatchQueue(label: "com.airseam.companion.net")
    private var recvBuffer = Data()
    private var useBackupHost = false
    private var reconnectWork: DispatchWorkItem?
    private var isConnected = false
    private var lastRttMs: Int?
    private var lastErrorText: String = ""
    private var activeTargetHost: String = ""
    private var discoveredPCs: [DiscoveredPC] = []
    private var discoveredAirPlayNames: [String] = []
    private var hasPromptedPairing = false
    private var pairingDialogOpen = false
    private let logPath = "/tmp/airseam-companion.log"

    private var displayChoice: DisplayChoice = .auto
    private var leftButtonDown = false
    private var rightButtonDown = false
    private var lastClickTime: TimeInterval = 0
    private var lastClickPoint: CGPoint = .zero
    private var clickCount: Int64 = 1
    private var virtualCursor: CGPoint?
    private var lastInjectTime: CFAbsoluteTime = 0

    private var pasteboardTimer: Timer?
    private var axPollTimer: Timer?
    private var lastReportedAxTrusted: Bool = AXIsProcessTrusted()
    private var hasAlertedAxInvalid = false
    private var pressedKeycodes: Set<CGKeyCode> = []
    private var lastChangeCount: Int = NSPasteboard.general.changeCount
    private var lastRemoteClipboard: String = ""

    private let isZh: Bool = Locale.preferredLanguages.first?.lowercased().hasPrefix("zh") ?? false
    private func t(_ zh: String, _ en: String) -> String { isZh ? zh : en }

    private let eventSource: CGEventSource? = {
        let src = CGEventSource(stateID: .hidSystemState)
        src?.localEventsSuppressionInterval = 0.0
        return src
    }()
    private let modifierKeycodes: Set<CGKeyCode> = [
        0x36, 0x37, 0x38, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E
    ]

    private var configURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".config/airseam-companion.json")
    }

    private var legacyConfigURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".config/airflow-companion.json")
    }

    private var launchAgentURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/com.airseam.companion.plist")
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        try? "".write(toFile: logPath, atomically: true, encoding: .utf8)
        loadConfig()
        parseCliArgs()
        writeLog("launched v3.2.0 lang=\(isZh ? "zh" : "en") host=\(config.host) backup=\(config.backupHost ?? "") port=\(config.port) tokenLen=\(config.token.count)")
        setupStatusBar()
        let trusted = promptAccessibilityIfNeeded(prompt: true)
        lastReportedAxTrusted = trusted
        writeLog("accessibility trusted=\(trusted)")
        startClipboardWatcher()
        startAccessibilityWatcher()
        startBonjourBrowser()
        startAirPlayBrowser()

        if !config.token.isEmpty && config.host != "127.0.0.1" {
            netQueue.async { [weak self] in
                self?.connectNext()
            }
        } else {
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
                guard let self = self else { return }
                if !self.isConnected && !self.hasPromptedPairing && !self.pairingDialogOpen {
                    self.hasPromptedPairing = true
                    self.showPairingDialog()
                }
            }
        }
    }

    private func writeLog(_ msg: String) {
        let df = ISO8601DateFormatter()
        let line = "[\(df.string(from: Date()))] \(msg)\n"
        if let handle = FileHandle(forWritingAtPath: logPath) {
            handle.seekToEndOfFile()
            if let data = line.data(using: .utf8) {
                handle.write(data)
            }
            handle.closeFile()
        } else {
            try? line.write(toFile: logPath, atomically: true, encoding: .utf8)
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        pasteboardTimer?.invalidate()
        axPollTimer?.invalidate()
        releaseAllInputs()
        airplayBrowser?.cancel()
        browser?.cancel()
        connection?.cancel()
    }

    private func loadConfig() {
        let fm = FileManager.default
        if !fm.fileExists(atPath: configURL.path), fm.fileExists(atPath: legacyConfigURL.path) {
            try? fm.createDirectory(at: configURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? fm.copyItem(at: legacyConfigURL, to: configURL)
        }
        let srcURL = fm.fileExists(atPath: configURL.path) ? configURL : legacyConfigURL
        guard let data = try? Data(contentsOf: srcURL),
              let decoded = try? JSONDecoder().decode(CompanionConfig.self, from: data) else {
            return
        }
        config = decoded
    }

    private func saveConfig() {
        let dir = configURL.deletingLastPathComponent()
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let data = try? encoder.encode(config) {
            try? data.write(to: configURL, options: .atomic)
        }
    }

    private func parseCliArgs() {
        let args = CommandLine.arguments
        for i in 0..<args.count {
            if args[i] == "--host", i + 1 < args.count {
                config.host = args[i + 1]
            } else if args[i] == "--port", i + 1 < args.count, let p = UInt16(args[i + 1]) {
                config.port = p
            } else if args[i] == "--token", i + 1 < args.count {
                config.token = args[i + 1]
            }
        }
    }

    @discardableResult
    private func promptAccessibilityIfNeeded(prompt: Bool) -> Bool {
        let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
        let opts = [key: prompt] as CFDictionary
        return AXIsProcessTrustedWithOptions(opts)
    }

    private func setupStatusBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "Airseam"

        let menu = NSMenu()
        menu.delegate = self
        statusMenuItem = NSMenuItem(title: t("状态：等待连接 Windows…", "Status: Waiting for Windows…"), action: nil, keyEquivalent: "")
        statusMenuItem.isEnabled = false
        menu.addItem(statusMenuItem)

        detailMenuItem = NSMenuItem(title: t("目标：-", "Target: -"), action: nil, keyEquivalent: "")
        detailMenuItem.isEnabled = false
        menu.addItem(detailMenuItem)

        let pairItem = NSMenuItem(title: t("配对 / 修改 Windows 连接…", "Pair / Edit Windows Host…"), action: #selector(openPairingDialog), keyEquivalent: "p")
        pairItem.target = self
        menu.addItem(pairItem)

        let resetPairItem = NSMenuItem(title: t("取消配对并重置配置", "Unpair & Reset Config"), action: #selector(resetPairing), keyEquivalent: "")
        resetPairItem.target = self
        menu.addItem(resetPairItem)

        let discoveredRoot = NSMenuItem(title: t("发现的 Windows 电脑", "Discovered Windows PCs"), action: nil, keyEquivalent: "")
        discoveredMenu = NSMenu()
        discoveredRoot.submenu = discoveredMenu
        menu.addItem(discoveredRoot)
        rebuildDiscoveredMenu()

        let reconnectItem = NSMenuItem(title: t("立即重连", "Reconnect Now"), action: #selector(reconnectNow), keyEquivalent: "r")
        reconnectItem.target = self
        menu.addItem(reconnectItem)

        menu.addItem(NSMenuItem.separator())

        let displayRoot = NSMenuItem(title: t("目标显示器", "Target Display"), action: nil, keyEquivalent: "")
        displayMenu = NSMenu()
        displayRoot.submenu = displayMenu
        menu.addItem(displayRoot)
        rebuildDisplayMenu()

        accessMenuItem = NSMenuItem(title: t("检查辅助功能权限", "Check Accessibility Permission"), action: #selector(checkAccessibility), keyEquivalent: "")
        accessMenuItem.target = self
        menu.addItem(accessMenuItem)

        loginMenuItem = NSMenuItem(title: t("登录时自动启动", "Launch at Login"), action: #selector(toggleLaunchAtLogin), keyEquivalent: "")
        loginMenuItem.target = self
        menu.addItem(loginMenuItem)

        menu.addItem(NSMenuItem.separator())
        let quitItem = NSMenuItem(title: t("退出 Airseam 伴侣", "Quit Airseam Companion"), action: #selector(quitApp), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        statusItem.menu = menu
    }

    func menuWillOpen(_ menu: NSMenu) {
        rebuildDisplayMenu()
        rebuildDiscoveredMenu()
        let trusted = AXIsProcessTrusted()
        accessMenuItem.title = trusted
            ? t("辅助功能权限：已授权 ✓", "Accessibility: Granted ✓")
            : t("⚠ 辅助功能未生效（若已勾选请点「-」移除再重加）", "⚠ Accessibility Inactive (remove '-' and re-add)")
        loginMenuItem.state = isLaunchAtLoginEnabled() ? .on : .off
        updateDetailText()
    }

    // MARK: - Bonjour Auto-Discovery

    private func startBonjourBrowser() {
        let params = NWParameters.tcp
        let descriptor = NWBrowser.Descriptor.bonjourWithTXTRecord(type: "_airseam-link._tcp", domain: "local.")
        let b = NWBrowser(for: descriptor, using: params)
        browser = b
        b.browseResultsChangedHandler = { [weak self] results, _ in
            guard let self = self else { return }
            var found: [DiscoveredPC] = []
            for res in results {
                var pcName = "Windows PC"
                var port: UInt16 = 24810
                if case .service(let name, _, _, _) = res.endpoint {
                    pcName = name
                }
                var ipVal: String?
                var hostVal: String?
                if case .bonjour(let txt) = res.metadata {
                    let dict = txt.dictionary
                    if let s = dict["ip"], !s.isEmpty { ipVal = s }
                    if let h = dict["host"], !h.isEmpty { hostVal = h }
                    if let pStr = dict["port"], let p = UInt16(pStr) { port = p }
                }
                if ipVal != nil || hostVal != nil {
                    found.append(DiscoveredPC(name: pcName, ip: ipVal, host: hostVal, port: port))
                }
            }
            self.discoveredPCs = found
            if !found.isEmpty {
                self.writeLog("bonjour discovered \(found.count) PC(s): \(found.map { "\($0.name)@\($0.ip ?? $0.host ?? "?")" }.joined(separator: ", "))")
            }
            if let first = found.first, let targetIP = first.ip ?? first.host {
                var changed = false
                if self.config.host == "127.0.0.1" || self.config.host.isEmpty {
                    self.config.host = targetIP
                    self.config.backupHost = first.host
                    self.config.port = first.port
                    changed = true
                } else if !self.isConnected && !self.config.token.isEmpty && targetIP != self.config.host {
                    self.config.host = targetIP
                    self.config.backupHost = first.host
                    changed = true
                }
                if changed {
                    self.saveConfig()
                    if !self.config.token.isEmpty && !self.isConnected {
                        self.connectNext()
                    }
                }
            }
            DispatchQueue.main.async {
                self.rebuildDiscoveredMenu()
            }
        }
        b.stateUpdateHandler = { [weak self] state in
            if case .failed(let err) = state {
                self?.writeLog("bonjour browser failed: \(err)")
            }
        }
        b.start(queue: netQueue)
    }

    private func startAirPlayBrowser() {
        let params = NWParameters.tcp
        let descriptor = NWBrowser.Descriptor.bonjour(type: "_airplay._tcp", domain: "local.")
        let b = NWBrowser(for: descriptor, using: params)
        airplayBrowser = b
        b.browseResultsChangedHandler = { [weak self] results, _ in
            guard let self = self else { return }
            var names = Set<String>()
            for res in results {
                if case .service(let name, _, _, _) = res.endpoint {
                    let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !trimmed.isEmpty {
                        names.insert(trimmed)
                    }
                }
            }
            let sorted = names.sorted()
            if sorted != self.discoveredAirPlayNames {
                self.discoveredAirPlayNames = sorted
                self.writeLog("airplay browser discovered: \(sorted)")
                if self.isConnected {
                    self.sendAirPlayScan()
                }
            }
        }
        b.stateUpdateHandler = { [weak self] state in
            if case .failed(let err) = state {
                self?.writeLog("airplay browser failed: \(err)")
            }
        }
        b.start(queue: netQueue)
    }

    private func sendAirPlayScan() {
        sendJSON(["type": "airplay_scan", "names": discoveredAirPlayNames])
    }

    private func rebuildDiscoveredMenu() {
        discoveredMenu?.removeAllItems()
        if discoveredPCs.isEmpty {
            let empty = NSMenuItem(title: t("未扫描到运行中的 Airseam（请确认同一 Wi-Fi）", "No running Airseam PC found (same Wi-Fi required)"), action: nil, keyEquivalent: "")
            empty.isEnabled = false
            discoveredMenu?.addItem(empty)
            return
        }
        for (idx, pc) in discoveredPCs.enumerated() {
            let addr = pc.ip ?? pc.host ?? ""
            let item = NSMenuItem(
                title: t("\(pc.name)（\(addr)）", "\(pc.name) (\(addr))"),
                action: #selector(selectDiscoveredPC(_:)),
                keyEquivalent: ""
            )
            item.target = self
            item.tag = idx
            if addr == config.host {
                item.state = .on
            }
            discoveredMenu?.addItem(item)
        }
    }

    @objc private func selectDiscoveredPC(_ sender: NSMenuItem) {
        let idx = sender.tag
        guard idx >= 0 && idx < discoveredPCs.count else { return }
        let pc = discoveredPCs[idx]
        if let ip = pc.ip ?? pc.host {
            config.host = ip
            config.backupHost = pc.host
            config.port = pc.port
            saveConfig()
            if config.token.isEmpty {
                showPairingDialog()
            } else {
                reconnectNow()
            }
        }
    }

    // MARK: - Native GUI Pairing Dialog

    @objc private func openPairingDialog() {
        showPairingDialog()
    }

    @objc private func resetPairing() {
        writeLog("reset pairing requested")
        try? FileManager.default.removeItem(at: configURL)
        config = CompanionConfig(host: "127.0.0.1", backupHost: nil, port: 24810, token: "")
        reconnectWork?.cancel()
        connection?.cancel()
        isConnected = false
        lastErrorText = ""
        activeTargetHost = ""
        releaseAllInputs()
        updateStatusUI()
        showPairingDialog()
    }

    private func showPairingDialog() {
        guard !pairingDialogOpen else { return }
        pairingDialogOpen = true
        defer { pairingDialogOpen = false }

        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = t("连接 Windows 端 Airseam", "Connect to Airseam on Windows")
        alert.informativeText = t(
            "在 Windows 投屏等待页或「设置 → Mac 控制」可查看 IP 与 6 位配对口令。",
            "Find the Windows IP and 6-digit pairing code on the Airseam waiting screen or Settings -> Mac Control."
        )
        alert.alertStyle = .informational
        alert.addButton(withTitle: t("连接并保存", "Connect & Save"))
        alert.addButton(withTitle: t("取消", "Cancel"))

        let container = NSView(frame: NSRect(x: 0, y: 0, width: 320, height: 96))

        let defaultHost: String
        if !config.host.isEmpty && config.host != "127.0.0.1" {
            defaultHost = config.host
        } else if let first = discoveredPCs.first {
            defaultHost = first.ip ?? first.host ?? ""
        } else {
            defaultHost = ""
        }

        let hostLabel = NSTextField(labelWithString: t("Windows IP：", "Windows IP:"))
        hostLabel.frame = NSRect(x: 0, y: 66, width: 92, height: 22)
        let hostField = NSTextField(string: defaultHost)
        hostField.placeholderString = t("例如 192.168.10.40", "e.g. 192.168.10.40")
        hostField.frame = NSRect(x: 96, y: 64, width: 220, height: 24)

        let tokenLabel = NSTextField(labelWithString: t("6 位配对码：", "Pairing Code:"))
        tokenLabel.frame = NSRect(x: 0, y: 34, width: 92, height: 22)
        let tokenField = NSTextField(string: config.token)
        tokenField.placeholderString = t("输入 Windows 端显示的 6 位数字", "6-digit code shown on Windows")
        tokenField.frame = NSRect(x: 96, y: 32, width: 220, height: 24)

        let portLabel = NSTextField(labelWithString: t("服务端口：", "Link Port:"))
        portLabel.frame = NSRect(x: 0, y: 2, width: 92, height: 22)
        let portField = NSTextField(string: String(config.port))
        portField.frame = NSRect(x: 96, y: 0, width: 100, height: 24)

        container.addSubview(hostLabel)
        container.addSubview(hostField)
        container.addSubview(tokenLabel)
        container.addSubview(tokenField)
        container.addSubview(portLabel)
        container.addSubview(portField)
        alert.accessoryView = container

        let resp = alert.runModal()
        guard resp == .alertFirstButtonReturn else { return }

        let h = hostField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        let t = tokenField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        let p = UInt16(portField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)) ?? 24810
        guard !h.isEmpty else { return }

        config.host = h
        config.token = t
        config.port = p
        lastErrorText = ""
        saveConfig()
        writeLog("pairing dialog saved host=\(h) port=\(p) tokenLen=\(t.count)")
        reconnectNow()
    }

    // MARK: - Launch at Login

    private func isLaunchAtLoginEnabled() -> Bool {
        FileManager.default.fileExists(atPath: launchAgentURL.path)
    }

    @objc private func toggleLaunchAtLogin() {
        let fm = FileManager.default
        if isLaunchAtLoginEnabled() {
            try? fm.removeItem(at: launchAgentURL)
            writeLog("launch at login disabled")
        } else {
            let exePath = Bundle.main.executablePath ?? "/Applications/Airseam Companion.app/Contents/MacOS/AirseamCompanion"
            let dir = launchAgentURL.deletingLastPathComponent()
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
            let plist: [String: Any] = [
                "Label": "com.airseam.companion",
                "ProgramArguments": [exePath],
                "RunAtLoad": true,
            ]
            if let data = try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0) {
                try? data.write(to: launchAgentURL, options: .atomic)
            }
            writeLog("launch at login enabled: \(exePath)")
        }
        loginMenuItem.state = isLaunchAtLoginEnabled() ? .on : .off
    }

    // MARK: - Actions & Displays

    @objc private func reconnectNow() {
        writeLog("manual reconnect requested")
        lastErrorText = ""
        netQueue.async { [weak self] in
            self?.connectNext()
        }
    }

    @objc private func checkAccessibility() {
        let ok = promptAccessibilityIfNeeded(prompt: true)
        writeLog("checkAccessibility trusted=\(ok)")
        if !ok, let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
        updateStatusUI()
    }

    @objc private func quitApp() {
        NSApplication.shared.terminate(nil)
    }

    private func activeDisplays() -> [CGDirectDisplayID] {
        var count: UInt32 = 0
        CGGetActiveDisplayList(0, nil, &count)
        guard count > 0 else { return [CGMainDisplayID()] }
        var ids = [CGDirectDisplayID](repeating: 0, count: Int(count))
        CGGetActiveDisplayList(count, &ids, &count)
        return Array(ids.prefix(Int(count)))
    }

    private func targetDisplayID() -> CGDirectDisplayID {
        let ids = activeDisplays()
        switch displayChoice {
        case .main:
            return CGMainDisplayID()
        case .specific(let id):
            if ids.contains(id) { return id }
            return CGMainDisplayID()
        case .auto:
            if let ext = ids.first(where: { CGDisplayIsBuiltin($0) == 0 }) {
                return ext
            }
            return CGMainDisplayID()
        }
    }

    private func rebuildDisplayMenu() {
        displayMenu.removeAllItems()

        let autoItem = NSMenuItem(title: t("自动（优先 AirPlay 扩展屏）", "Auto (Prefer AirPlay Extended)"), action: #selector(selectAutoDisplay), keyEquivalent: "")
        autoItem.target = self
        autoItem.state = (displayChoice == .auto) ? .on : .off
        displayMenu.addItem(autoItem)

        let mainItem = NSMenuItem(title: t("主显示器", "Main Display"), action: #selector(selectMainDisplay), keyEquivalent: "")
        mainItem.target = self
        mainItem.state = (displayChoice == .main) ? .on : .off
        displayMenu.addItem(mainItem)

        displayMenu.addItem(NSMenuItem.separator())
        for (idx, id) in activeDisplays().enumerated() {
            let b = CGDisplayBounds(id)
            let tag = CGDisplayIsBuiltin(id) != 0 ? t("内建", "Built-in") : t("外接/AirPlay", "External/AirPlay")
            let title = t(
                "显示器 \(idx + 1)（\(Int(b.width))×\(Int(b.height)) · \(tag)）",
                "Display \(idx + 1) (\(Int(b.width))×\(Int(b.height)) · \(tag))"
            )
            let item = NSMenuItem(title: title, action: #selector(selectSpecificDisplay(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = NSNumber(value: id)
            item.state = (displayChoice == .specific(id)) ? .on : .off
            displayMenu.addItem(item)
        }
    }

    @objc private func selectAutoDisplay() {
        displayChoice = .auto
        rebuildDisplayMenu()
    }

    @objc private func selectMainDisplay() {
        displayChoice = .main
        rebuildDisplayMenu()
    }

    @objc private func selectSpecificDisplay(_ sender: NSMenuItem) {
        if let num = sender.representedObject as? NSNumber {
            displayChoice = .specific(num.uint32Value)
            rebuildDisplayMenu()
        }
    }

    private func updateDetailText() {
        let hostText = activeTargetHost.isEmpty ? config.host : activeTargetHost
        if lastErrorText.isEmpty {
            detailMenuItem.title = t("目标：\(hostText):\(config.port)", "Target: \(hostText):\(config.port)")
        } else {
            detailMenuItem.title = t("详情：\(lastErrorText)", "Detail: \(lastErrorText)")
        }
    }

    private func updateStatusUI() {
        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            let trusted = AXIsProcessTrusted()
            self.accessMenuItem.title = trusted
                ? self.t("辅助功能权限：已授权 ✓", "Accessibility: Granted ✓")
                : self.t("⚠ 辅助功能未生效（若已勾选请点「-」移除再重加）", "⚠ Accessibility Inactive (remove '-' and re-add)")
            self.updateDetailText()
            if self.isConnected {
                let rttText = self.lastRttMs.map { " · \($0)ms" } ?? ""
                self.statusItem.button?.title = trusted ? "Airseam ✓" : "Airseam ⚠"
                self.statusMenuItem.title = trusted
                    ? self.t("状态：已连接 Windows\(rttText)", "Status: Connected\(rttText)")
                    : self.t("状态：已连接（⚠ 未获辅助功能权限，点击/键盘无效）", "Status: Connected (⚠ Accessibility required)")
            } else if self.config.token.isEmpty || self.config.host == "127.0.0.1" {
                self.statusItem.button?.title = "Airseam ⚙"
                self.statusMenuItem.title = self.t(
                    "状态：未配对（点击「配对 / 修改 Windows 连接」）",
                    "Status: Not Paired (Click Pair / Edit Windows Host)"
                )
            } else {
                self.statusItem.button?.title = "Airseam…"
                let hostText = self.activeTargetHost.isEmpty ? self.config.host : self.activeTargetHost
                self.statusMenuItem.title = self.t(
                    "状态：等待连接 \(hostText):\(self.config.port)",
                    "Status: Connecting to \(hostText):\(self.config.port)…"
                )
            }
        }
    }

    // MARK: - TCP Client

    private func connectNext() {
        reconnectWork?.cancel()
        connection?.cancel()
        recvBuffer.removeAll(keepingCapacity: false)

        let targetHost: String
        if useBackupHost, let b = config.backupHost, !b.isEmpty {
            targetHost = b
        } else {
            targetHost = config.host
        }
        useBackupHost.toggle()
        activeTargetHost = targetHost

        guard !targetHost.isEmpty, targetHost != "127.0.0.1" else {
            updateStatusUI()
            return
        }

        let tcpOpts = NWProtocolTCP.Options()
        tcpOpts.noDelay = true
        let params = NWParameters(tls: nil, tcp: tcpOpts)
        guard let nwPort = NWEndpoint.Port(rawValue: config.port) else { return }
        let conn = NWConnection(host: NWEndpoint.Host(targetHost), port: nwPort, using: params)
        connection = conn
        writeLog("connecting to \(targetHost):\(config.port)")

        conn.stateUpdateHandler = { [weak self, weak conn] state in
            guard let self = self, let conn = conn, self.connection === conn else { return }
            switch state {
            case .preparing:
                self.writeLog("state=preparing (\(targetHost))")
            case .ready:
                self.reconnectWork?.cancel()
                self.isConnected = true
                self.lastErrorText = ""
                self.writeLog("state=ready (\(targetHost))")
                self.sendHello()
                self.updateStatusUI()
                self.receiveLoop(conn)
            case .waiting(let err):
                self.isConnected = false
                self.lastErrorText = self.t(
                    "等待网络/权限：\(err.localizedDescription)",
                    "Waiting for network/permission: \(err.localizedDescription)"
                )
                self.writeLog("state=waiting (\(targetHost)): \(err)")
                DispatchQueue.main.async { self.releaseAllInputs() }
                self.updateStatusUI()
                // 给 macOS 15+ 本地网络弹窗留出授权时间，6 秒未恢复再切换备用地址重连
                self.scheduleReconnect(delay: 6.0)
            case .failed(let err):
                self.isConnected = false
                self.lastErrorText = self.t(
                    "连接失败：\(err.localizedDescription)",
                    "Connection failed: \(err.localizedDescription)"
                )
                self.writeLog("state=failed (\(targetHost)): \(err)")
                DispatchQueue.main.async { self.releaseAllInputs() }
                self.updateStatusUI()
                self.scheduleReconnect(delay: 2.0)
            case .cancelled:
                self.isConnected = false
                self.writeLog("state=cancelled (\(targetHost))")
                DispatchQueue.main.async { self.releaseAllInputs() }
                self.updateStatusUI()
            default:
                break
            }
        }
        conn.start(queue: netQueue)
        updateStatusUI()
    }

    private func scheduleReconnect(delay: TimeInterval = 2.0) {
        reconnectWork?.cancel()
        let work = DispatchWorkItem { [weak self] in
            self?.connectNext()
        }
        reconnectWork = work
        netQueue.asyncAfter(deadline: .now() + delay, execute: work)
    }

    private func sendJSON(_ dict: [String: Any]) {
        guard let conn = connection, isConnected,
              var data = try? JSONSerialization.data(withJSONObject: dict) else {
            return
        }
        data.append(0x0A)
        conn.send(content: data, completion: .contentProcessed { _ in })
    }

    private func sendHello() {
        let name = Host.current().localizedName ?? "Mac"
        let trusted = AXIsProcessTrusted()
        lastReportedAxTrusted = trusted
        sendJSON([
            "type": "hello",
            "version": 1,
            "token": config.token,
            "deviceName": name,
            "axTrusted": trusted,
        ])
    }

    private func receiveLoop(_ conn: NWConnection) {
        conn.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self, weak conn] data, _, isComplete, error in
            guard let self = self, let conn = conn, self.connection === conn else { return }
            if let data = data, !data.isEmpty {
                self.recvBuffer.append(data)
                var mainBatch: [[String: Any]] = []
                while let nl = self.recvBuffer.firstIndex(of: 0x0A) {
                    let line = self.recvBuffer.subdata(in: self.recvBuffer.startIndex..<nl)
                    self.recvBuffer.removeSubrange(self.recvBuffer.startIndex...nl)
                    if let obj = self.handleNetworkLine(line) {
                        mainBatch.append(obj)
                    }
                }
                if !mainBatch.isEmpty {
                    DispatchQueue.main.async {
                        for obj in mainBatch {
                            self.handleMainEvent(obj)
                        }
                    }
                }
            }
            if isComplete || error != nil {
                self.isConnected = false
                DispatchQueue.main.async { self.releaseAllInputs() }
                self.updateStatusUI()
                self.scheduleReconnect()
                return
            }
            self.receiveLoop(conn)
        }
    }

    private func handleNetworkLine(_ line: Data) -> [String: Any]? {
        guard !line.isEmpty,
              let obj = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
              let type = obj["type"] as? String else {
            return nil
        }
        switch type {
        case "welcome":
            writeLog("handshake welcome ok")
            lastErrorText = ""
            updateStatusUI()
            sendAirPlayScan()
            if !AXIsProcessTrusted() {
                DispatchQueue.main.async { self.promptReauthorizeAccessibilityIfNeeded() }
            }
            return nil
        case "error":
            let reason = (obj["reason"] as? String) ?? "unknown"
            writeLog("server error: \(reason)")
            lastErrorText = (reason == "bad_token")
                ? t("配对口令不匹配（点「配对 / 修改 Windows 连接」重输 6 位口令）", "Invalid pairing code (open Pair / Edit Windows Host)")
                : t("服务端拒绝：\(reason)", "Server rejected: \(reason)")
            isConnected = false
            updateStatusUI()
            return nil
        case "ping":
            if let ts = obj["ts"] {
                sendJSON(["type": "pong", "ts": ts])
            }
            return nil
        default:
            return obj
        }
    }

    private func handleMainEvent(_ obj: [String: Any]) {
        guard let type = obj["type"] as? String else { return }
        switch type {
        case "mouse_delta":
            let dx = (obj["dx"] as? NSNumber)?.doubleValue ?? 0
            let dy = (obj["dy"] as? NSNumber)?.doubleValue ?? 0
            if dx != 0 || dy != 0 {
                injectMouseDelta(dx: dx, dy: dy)
            }
        case "mouse_move":
            if let nx = obj["x"] as? Double, let ny = obj["y"] as? Double {
                injectMouseMove(nx: nx, ny: ny)
            }
        case "mouse_btn":
            if let btn = obj["btn"] as? String,
               let down = obj["down"] as? Bool {
                let nx = (obj["x"] as? NSNumber)?.doubleValue
                let ny = (obj["y"] as? NSNumber)?.doubleValue
                injectMouseButton(btn: btn, down: down, nx: nx, ny: ny)
            }
        case "mouse_scroll":
            let dx = Int32((obj["dx"] as? NSNumber)?.intValue ?? 0)
            let dy = Int32((obj["dy"] as? NSNumber)?.intValue ?? 0)
            injectScroll(dx: dx, dy: dy)
        case "key":
            if let code = (obj["code"] as? NSNumber)?.uint16Value,
               let down = obj["down"] as? Bool {
                let mods = obj["mods"] as? [String] ?? []
                injectKey(code: code, down: down, mods: mods)
            }
        case "clipboard":
            if let text = obj["text"] as? String, !text.isEmpty {
                applyRemoteClipboard(text)
            }
        case "release_all":
            releaseAllInputs()
        default:
            break
        }
    }

    private func startAccessibilityWatcher() {
        axPollTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            let trusted = AXIsProcessTrusted()
            if trusted != self.lastReportedAxTrusted {
                self.lastReportedAxTrusted = trusted
                self.writeLog("accessibility changed trusted=\(trusted)")
                if self.isConnected {
                    self.sendJSON(["type": "status", "axTrusted": trusted])
                }
                if trusted {
                    self.hasAlertedAxInvalid = false
                }
                self.updateStatusUI()
            }
        }
    }

    private func promptReauthorizeAccessibilityIfNeeded() {
        guard !AXIsProcessTrusted(), !hasAlertedAxInvalid, !pairingDialogOpen else { return }
        hasAlertedAxInvalid = true
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = t("Airseam Companion 需要重新授权辅助功能", "Airseam Companion Needs Accessibility Permission")
        alert.informativeText = t(
            "检测到当前辅助功能权限未生效（更新 App 后 macOS 会使旧授权失效，即使列表里看起来仍勾选）。\n\n请点击下方按钮打开系统设置 → 隐私与安全性 → 辅助功能：\n1. 选中 Airseam Companion 并点左下角「-」移除；\n2. 再点「+」重新添加并开启开关。",
            "Accessibility permission is inactive (macOS invalidates old grants after updating an app, even if the checkbox still appears checked).\n\nOpen System Settings -> Privacy & Security -> Accessibility:\n1. Select Airseam Companion and click '-' to remove it;\n2. Click '+' to add it again and toggle it on."
        )
        alert.alertStyle = .warning
        alert.addButton(withTitle: t("打开辅助功能设置", "Open Accessibility Settings"))
        alert.addButton(withTitle: t("稍后", "Later"))
        if alert.runModal() == .alertFirstButtonReturn,
           let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }

    private func releaseAllInputs() {
        let pt = virtualCursor ?? currentCursorLocation()
        virtualCursor = nil
        var hadAny = !pressedKeycodes.isEmpty || leftButtonDown || rightButtonDown
        if leftButtonDown {
            leftButtonDown = false
            if let ev = CGEvent(mouseEventSource: eventSource, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left) {
                ev.post(tap: .cghidEventTap)
            }
        }
        if rightButtonDown {
            rightButtonDown = false
            if let ev = CGEvent(mouseEventSource: eventSource, mouseType: .rightMouseUp, mouseCursorPosition: pt, mouseButton: .right) {
                ev.post(tap: .cghidEventTap)
            }
        }
        let held = pressedKeycodes
        pressedKeycodes.removeAll()
        for code in held {
            if let ev = CGEvent(keyboardEventSource: eventSource, virtualKey: code, keyDown: false) {
                if modifierKeycodes.contains(code) {
                    ev.type = .flagsChanged
                }
                ev.flags = []
                ev.post(tap: .cghidEventTap)
            }
        }
        if hadAny {
            for modCode in modifierKeycodes {
                if let ev = CGEvent(keyboardEventSource: eventSource, virtualKey: modCode, keyDown: false) {
                    ev.type = .flagsChanged
                    ev.flags = []
                    ev.post(tap: .cghidEventTap)
                }
            }
            writeLog("released all held Mac inputs")
        }
    }

    // MARK: - Event Injection (Scheme A Relative + Fallback)

    private func currentCursorLocation() -> CGPoint {
        return CGEvent(source: nil)?.location ?? .zero
    }

    private func clampToDisplays(_ pt: CGPoint) -> CGPoint {
        let rects = activeDisplays().map { CGDisplayBounds($0) }
        for r in rects {
            if pt.x >= r.minX && pt.x < r.maxX && pt.y >= r.minY && pt.y < r.maxY {
                return pt
            }
        }
        var bestPt = pt
        var bestDist = Double.greatestFiniteMagnitude
        for r in rects {
            let cx = max(r.minX, min(r.maxX - 1.0, pt.x))
            let cy = max(r.minY, min(r.maxY - 1.0, pt.y))
            let dx = Double(pt.x - cx)
            let dy = Double(pt.y - cy)
            let d2 = dx * dx + dy * dy
            if d2 < bestDist {
                bestDist = d2
                bestPt = CGPoint(x: cx, y: cy)
            }
        }
        return bestPt
    }

    private func mappedPoint(nx: Double, ny: Double) -> CGPoint {
        let bounds = CGDisplayBounds(targetDisplayID())
        let cx = max(0.0, min(1.0, nx))
        let cy = max(0.0, min(1.0, ny))
        return CGPoint(
            x: bounds.origin.x + cx * max(1.0, bounds.size.width - 1.0),
            y: bounds.origin.y + cy * max(1.0, bounds.size.height - 1.0)
        )
    }

    private func injectMouseDelta(dx: Double, dy: Double) {
        let now = CFAbsoluteTimeGetCurrent()
        let base: CGPoint
        if let v = virtualCursor {
            if leftButtonDown || rightButtonDown {
                // Keep exact virtual position during drags/drawing so WindowServer lag never drops strokes.
                base = v
            } else if now - lastInjectTime > 0.12 {
                base = currentCursorLocation()
            } else if now - lastInjectTime > 0.035 {
                let sysPt = currentCursorLocation()
                base = hypot(sysPt.x - v.x, sysPt.y - v.y) > 45.0 ? sysPt : v
            } else {
                base = v
            }
        } else {
            base = currentCursorLocation()
        }

        let next = clampToDisplays(CGPoint(x: base.x + dx, y: base.y + dy))
        virtualCursor = next
        lastInjectTime = now
        let evType: CGEventType
        let button: CGMouseButton
        if leftButtonDown {
            evType = .leftMouseDragged
            button = .left
        } else if rightButtonDown {
            evType = .rightMouseDragged
            button = .right
        } else {
            evType = .mouseMoved
            button = .left
        }
        if let ev = CGEvent(mouseEventSource: eventSource, mouseType: evType, mouseCursorPosition: next, mouseButton: button) {
            ev.setIntegerValueField(.mouseEventDeltaX, value: Int64(dx.rounded()))
            ev.setIntegerValueField(.mouseEventDeltaY, value: Int64(dy.rounded()))
            ev.post(tap: .cghidEventTap)
        }
    }

    private func injectMouseMove(nx: Double, ny: Double) {
        let pt = mappedPoint(nx: nx, ny: ny)
        virtualCursor = pt
        lastInjectTime = CFAbsoluteTimeGetCurrent()
        let evType: CGEventType
        let button: CGMouseButton
        if leftButtonDown {
            evType = .leftMouseDragged
            button = .left
        } else if rightButtonDown {
            evType = .rightMouseDragged
            button = .right
        } else {
            evType = .mouseMoved
            button = .left
        }
        if let ev = CGEvent(mouseEventSource: eventSource, mouseType: evType, mouseCursorPosition: pt, mouseButton: button) {
            ev.post(tap: .cghidEventTap)
        }
    }

    private func injectMouseButton(btn: String, down: Bool, nx: Double?, ny: Double?) {
        let now = CFAbsoluteTimeGetCurrent()
        let pt: CGPoint
        if let nx = nx, let ny = ny {
            pt = mappedPoint(nx: nx, ny: ny)
        } else if let v = virtualCursor, (leftButtonDown || rightButtonDown || (now - lastInjectTime) <= 0.15) {
            pt = v
        } else {
            pt = currentCursorLocation()
        }
        virtualCursor = pt
        lastInjectTime = now

        let button: CGMouseButton
        let evType: CGEventType
        switch btn {
        case "right":
            button = .right
            evType = down ? .rightMouseDown : .rightMouseUp
            rightButtonDown = down
        case "middle":
            button = .center
            evType = down ? .otherMouseDown : .otherMouseUp
        default:
            button = .left
            evType = down ? .leftMouseDown : .leftMouseUp
            leftButtonDown = down
        }

        if down {
            let now = CFAbsoluteTimeGetCurrent()
            let dist = abs(pt.x - lastClickPoint.x) + abs(pt.y - lastClickPoint.y)
            if now - lastClickTime <= 0.45 && dist <= 6.0 {
                clickCount = min(3, clickCount + 1)
            } else {
                clickCount = 1
            }
            lastClickTime = now
            lastClickPoint = pt
        }

        if let ev = CGEvent(mouseEventSource: eventSource, mouseType: evType, mouseCursorPosition: pt, mouseButton: button) {
            ev.setIntegerValueField(.mouseEventClickState, value: clickCount)
            ev.post(tap: .cghidEventTap)
        }
    }

    private func injectScroll(dx: Int32, dy: Int32) {
        if let ev = CGEvent(scrollWheelEvent2Source: eventSource, units: .pixel, wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0) {
            ev.post(tap: .cghidEventTap)
        }
    }

    private func injectKey(code: CGKeyCode, down: Bool, mods: [String]) {
        if down {
            pressedKeycodes.insert(code)
        } else {
            pressedKeycodes.remove(code)
        }
        guard let ev = CGEvent(keyboardEventSource: eventSource, virtualKey: code, keyDown: down) else {
            return
        }
        if modifierKeycodes.contains(code) {
            ev.type = .flagsChanged
        }
        var flags: CGEventFlags = []
        for m in mods {
            switch m {
            case "cmd": flags.insert(.maskCommand)
            case "ctrl": flags.insert(.maskControl)
            case "alt": flags.insert(.maskAlternate)
            case "shift": flags.insert(.maskShift)
            default: break
            }
        }
        ev.flags = flags
        ev.post(tap: .cghidEventTap)
    }

    private static let concealedPasteboardTypes: Set<NSPasteboard.PasteboardType> = [
        NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"),
        NSPasteboard.PasteboardType("org.nspasteboard.TransientType"),
        NSPasteboard.PasteboardType("org.nspasteboard.AutoGeneratedType"),
        NSPasteboard.PasteboardType("com.agilebits.onepassword"),
        NSPasteboard.PasteboardType("de.petermaurer.TransientPasteboardType"),
    ]

    private func isSensitivePasteboard(_ pb: NSPasteboard) -> Bool {
        guard let types = pb.types else { return false }
        return !Self.concealedPasteboardTypes.isDisjoint(with: Set(types))
    }

    private func startClipboardWatcher() {
        pasteboardTimer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            guard let self = self, self.isConnected else { return }
            let pb = NSPasteboard.general
            guard pb.changeCount != self.lastChangeCount else { return }
            self.lastChangeCount = pb.changeCount
            if self.isSensitivePasteboard(pb) { return }
            guard let text = pb.string(forType: .string), !text.isEmpty else { return }
            if text == self.lastRemoteClipboard { return }
            self.lastRemoteClipboard = text
            self.sendJSON(["type": "clipboard", "text": text])
        }
    }

    private func applyRemoteClipboard(_ text: String) {
        lastRemoteClipboard = text
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(text, forType: .string)
        lastChangeCount = pb.changeCount
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = AirseamCompanionApp()
app.delegate = delegate
app.run()
