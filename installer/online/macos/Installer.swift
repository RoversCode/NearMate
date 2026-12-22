import AppKit
import SwiftUI

private let installerGreen = Color(red: 0.13, green: 0.38, blue: 0.30)

private struct InstallButton: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.fontWeight(.medium).foregroundStyle(.white)
            .padding(.horizontal, 20).padding(.vertical, 9)
            .background(installerGreen.opacity(configuration.isPressed ? 0.8 : 1), in: Capsule())
    }
}

func sizeLabel(_ value: Int64) -> String {
    String(format: "%.2f GB", Double(value) / 1_000_000_000)
}

@MainActor
final class Installer: ObservableObject {
    let release: Release
    private let cache: URL
    @Published var full = false
    @Published var countdown: Int?
    private var firstOpen = true
    @Published var phase = "准备下载"
    @Published var completed: Int64 = 0
    @Published var message = ""
    @Published var active = false
    @Published var failed = false
    @Published var image: URL?
    @Published var paused = false
    private var signal: StopSignal?
    var total: Int64 { full ? release.image.bytes : release.componentBytes }

    init(release: Release, cacheRoot: URL = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]) {
        self.release = release
        self.cache = cacheRoot.appendingPathComponent("com.nearmate.installer/v" + release.version)
        selectPackage(full: false)
    }

    func schedule() async {
        guard firstOpen else { return }
        firstOpen = false
        countdown = 5
        while let seconds = countdown, seconds > 0 {
            do { try await Task.sleep(for: .seconds(1)) } catch { return }
            guard countdown != nil else { return }
            countdown = seconds - 1
        }
        if countdown == 0 { begin() }
    }

    func selectPackage(full: Bool) {
        guard !active else { return }
        self.full = full
        countdown = nil
        phase = "准备下载"
        completed = 0
        failed = false
        paused = false
        message = full ? "只从 GitHub 下载完整镜像。自动合并分卷，核对 SHA-256 后打开。" :
            "GitHub 程序 \(sizeLabel(release.core?.bytes ?? 0))，魔搭语音模型 \(sizeLabel(release.modelBytes))。已安装的模型通过校验后可直接复用。"
    }

    func pause() {
        phase = "正在暂停…"
        signal?.cancel()
    }

    func selectLocal() {
        countdown = nil
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "验证并打开"
        panel.message = "选择包含全部 \(release.macos.count) 个 DMG 分卷的文件夹可离线安装。只有程序组件 ZIP 时，将从魔搭补齐语音模型（最多 \(sizeLabel(release.modelBytes))）。"
        if panel.runModal() == .OK, let directory = panel.url { begin(local: directory) }
    }

    func begin(local: URL? = nil) {
        guard !active else { return }
        countdown = nil
        if let local, let core = release.core {
            let hasImage = release.macos.allSatisfy { FileManager.default.fileExists(atPath: local.appendingPathComponent($0.name).path) }
            full = hasImage || !FileManager.default.fileExists(atPath: local.appendingPathComponent(core.name).path)
        }
        let components = !full
        active = true
        failed = false
        paused = false
        completed = 0
        image = nil
        message = "暂停或关闭后可继续。下载完成后，在访达中将 NearMate 拖入“应用程序”。"
        let stop = StopSignal()
        signal = stop
        let cache = self.cache
        let base = URL(string: "https://github.com/RoversCode/NearMate/releases/download/v" + release.version + "/")!
        let release = self.release
        DispatchQueue.global(qos: .userInitiated).async {
            // 回调由一个文件的串行读写线程发出，限频以免高速下载挤占界面事件。
            var last: TimeInterval = 0
            var lastPhase = ""
            let knownModels = FileManager.default.urls(for: .applicationDirectory, in: [.userDomainMask, .localDomainMask])
                .map { $0.appendingPathComponent("NearMate.app/Contents/Resources/runtime/backend/ckpt") }
            let transfer = Transfer(release: release, cache: cache, baseURL: base, stop: stop,
                                    installedModels: knownModels) { phase, done in
                let now = ProcessInfo.processInfo.systemUptime
                guard lastPhase != phase || now - last >= 0.10 else { return }
                lastPhase = phase
                last = now
                DispatchQueue.main.async {
                    if !stop.cancelled { self.phase = phase; self.completed = done }
                }
            }
            let result = Result { try transfer.prepare(local: local, components: components) }
            DispatchQueue.main.async { self.finish(result, stopped: stop.cancelled) }
        }
    }

    private func finish(_ result: Result<URL, Error>, stopped: Bool) {
        active = false
        signal = nil
        if stopped {
            phase = "已暂停"
            message = "进度已保留。继续时会先检查已有文件。"
            paused = true
            return
        }
        switch result {
        case .failure(let error):
            phase = "准备未完成"
            failed = true
            message = error is URLError ? "连接失败，请检查网络后重试。已有进度已保留。" : error.localizedDescription
        case .success(let url):
            image = url
            completed = total
            let opened = NSWorkspace.shared.open(url)
            phase = "已校验，可以安装"
            message = opened ? "在访达中将 NearMate 拖入“应用程序”。替换旧版本前，请退出正在运行的 NearMate。" :
                "未能自动打开。请选择“在访达中显示”查看已验证的文件。"
        }
    }
}

struct InstallerView: View {
    @ObservedObject var model: Installer
    private var size: String { sizeLabel(model.total) }

    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack(spacing: 14) {
                Image(nsImage: NSApplication.shared.applicationIconImage)
                    .resizable().scaledToFit().frame(width: 64, height: 64)
                VStack(alignment: .leading, spacing: 5) {
                    Text("安装 NearMate").font(.system(size: 25, weight: .semibold))
                    Text("Apple Silicon   ·   macOS \(model.release.minimum) 或更高版本")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Text("v" + model.release.version)
                    .font(.system(.callout, design: .rounded).weight(.medium))
                    .padding(.horizontal, 10).padding(.vertical, 5)
                    .background(installerGreen.opacity(0.10), in: Capsule())
            }
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(model.countdown.map { "\($0) 秒后开始下载" } ?? model.phase).font(.headline)
                    Spacer()
                    Text(model.completed == 0 ? "最多 " + size : sizeLabel(model.completed) + " / " + size)
                        .monospacedDigit().foregroundStyle(.secondary)
                }
                ProgressView(value: Double(model.completed), total: Double(model.total))
                    .tint(installerGreen).accessibilityLabel("文件进度")
                Text(model.message).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
                    .foregroundStyle(model.failed ? Color.red : Color.secondary)
                    .frame(maxWidth: .infinity, minHeight: 38, alignment: .topLeading)
            }
            .padding(18).background(.background, in: RoundedRectangle(cornerRadius: 14))
            VStack(alignment: .leading, spacing: 8) {
                if model.image == nil {
                    Toggle("使用 GitHub 完整包（\(sizeLabel(model.release.image.bytes))）", isOn: Binding(
                        get: { model.full }, set: { model.selectPackage(full: $0) }
                    )).disabled(model.active)
                }
                Label("建议预留 12 GB。首次使用时按需下载语音合成模型。", systemImage: "internaldrive")
            }
            .font(.callout).foregroundStyle(.secondary)
            HStack {
                if let url = model.image {
                    Button("在访达中显示") { NSWorkspace.shared.activateFileViewerSelecting([url]) }
                    Spacer()
                    Button("完成") { NSApplication.shared.terminate(nil) }.buttonStyle(InstallButton())
                } else if model.active {
                    Spacer()
                    Button("暂停") { model.pause() }.disabled(model.phase == "正在暂停…")
                } else {
                    Button("本地文件…") { model.selectLocal() }
                    Spacer()
                    if model.countdown != nil {
                        Button("暂不下载") { model.countdown = nil }.keyboardShortcut(.cancelAction)
                    }
                    Button(model.failed ? "重试" : model.paused ? "继续下载" : "开始下载") {
                        model.begin()
                    }.buttonStyle(InstallButton()).keyboardShortcut(.defaultAction)
                }
            }.controlSize(.large)
        }
        .frame(width: 452).padding(.horizontal, 30).padding(.vertical, 26)
        .background(Color(nsColor: .windowBackgroundColor))
        .tint(installerGreen)
    }
}

final class InstallerDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

#if !INSTALLER_TESTS
@main
struct NearMateInstaller: App {
    @NSApplicationDelegateAdaptor(InstallerDelegate.self) var delegate
    @StateObject private var model = Installer(release: try! JSONDecoder().decode(
        Release.self, from: Data(embeddedManifest.utf8)
    ))

    var body: some Scene {
        Window("NearMate 安装器", id: "setup") {
            InstallerView(model: model).task { await model.schedule() }
        }.windowStyle(.hiddenTitleBar).windowResizability(.contentSize)
    }
}
#endif
