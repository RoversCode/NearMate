import CryptoKit
import Darwin
import Foundation

struct Asset: Decodable {
    let name: String
    let bytes: Int64
    let sha256: String
    let url: URL?
    let target: String?
}

struct Release: Decodable {
    let version: String
    let minimum: String
    let macos: [Asset]
    let image: Asset
    let core: Asset?
    let executable: Asset?
    let models: [Asset]?

    var componentBytes: Int64 {
        guard let core, let models else { return image.bytes }
        return models.reduce(core.bytes) { $0 + $1.bytes }
    }

    var modelBytes: Int64 { models?.reduce(0) { $0 + $1.bytes } ?? 0 }
}

struct InstallError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
    init(_ message: String) { self.message = message }
}

// 可变状态始终由同一把锁保护，取消 URLSessionTask 时已释放锁。
final class StopSignal: @unchecked Sendable {
    private let lock = NSLock()
    private var stopped = false
    private var task: URLSessionTask?

    var cancelled: Bool { lock.withLock { stopped } }

    func cancel() {
        let pending = lock.withLock { stopped = true; return task }
        pending?.cancel()
    }

    func track(_ value: URLSessionTask?) {
        if lock.withLock({ task = value; return stopped }) { value?.cancel() }
    }

    func check() throws {
        if cancelled { throw CancellationError() }
    }
}

// 每个请求独占一个串行回调队列，响应头通过校验前不改变断点。磁盘写入不在主线程执行。
private final class Request: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let output: FileHandle
    private let asset: Asset
    private let progress: (Int64) -> Void
    private let finished = DispatchSemaphore(value: 0)
    private var offset: Int64
    private var failure: Error?

    init(output: FileHandle, asset: Asset, offset: Int64, progress: @escaping (Int64) -> Void) {
        self.output = output
        self.asset = asset
        self.offset = offset
        self.progress = progress
    }

    func run(url: URL, stop: StopSignal) throws {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 45
        configuration.timeoutIntervalForResource = 24 * 60 * 60
        configuration.urlCache = nil
        configuration.urlCredentialStorage = nil
        configuration.httpCookieStorage = nil
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
        var request = URLRequest(url: url)
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        request.setValue("NearMate-Installer", forHTTPHeaderField: "User-Agent")
        if offset > 0 { request.setValue("bytes=\(offset)-", forHTTPHeaderField: "Range") }
        let task = session.dataTask(with: request)
        stop.track(task)
        defer { stop.track(nil); session.finishTasksAndInvalidate() }
        task.resume()
        finished.wait()
        try stop.check()
        if let failure { throw failure }
        if offset != asset.bytes { throw URLError(.networkConnectionLost) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        guard let url = request.url, url.scheme == "https", let host = url.host,
              (asset.url == nil ? host == "github.com" || host.hasSuffix(".githubusercontent.com")
                                : host.hasSuffix(".modelscope.cn")) else {
            failure = InstallError("下载地址跳转异常，请从官方发布页重试。")
            return completionHandler(nil)
        }
        var next = request
        if offset > 0 { next.setValue("bytes=\(offset)-", forHTTPHeaderField: "Range") }
        completionHandler(next)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask,
                    didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        do {
            guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
            switch http.statusCode {
            case 200:
                // 有的下载节点忽略 Range 并返回整个文件，此时只能从头写这一卷。
                offset = 0
            case 206:
                let range = "bytes \(offset)-\(asset.bytes - 1)/\(asset.bytes)"
                guard http.value(forHTTPHeaderField: "Content-Range") == range else {
                    throw InstallError("服务器返回的续传位置不正确，已保留上次进度。")
                }
            case 404:
                if asset.url != nil { throw InstallError("魔搭模型暂时不可用，可切换到完整包。") }
                throw InstallError("此版本暂未公开或附件不存在。已有分卷时可选择本地文件夹。")
            case 408, 429, 500...599:
                throw URLError(.resourceUnavailable)
            default:
                throw InstallError("下载失败（HTTP \(http.statusCode)），请稍后重试。")
            }
            guard response.expectedContentLength < 0 || response.expectedContentLength == asset.bytes - offset else {
                throw InstallError("分卷大小与当前版本不符，请检查下载来源。")
            }
            try output.truncate(atOffset: UInt64(offset))
            try output.seek(toOffset: UInt64(offset))
            completionHandler(.allow)
        } catch {
            failure = error
            completionHandler(.cancel)
        }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard failure == nil else { return }
        do {
            guard data.count <= asset.bytes - offset else { throw InstallError("分卷超过预期大小。") }
            try output.write(contentsOf: data)
            offset += Int64(data.count)
            progress(offset)
        } catch {
            failure = error
            dataTask.cancel()
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if failure == nil { failure = error }
        finished.signal()
    }
}

final class Transfer {
    private let release: Release
    private let cache: URL
    private let baseURL: URL
    private let installedModels: [URL]
    private let stop: StopSignal
    private let report: (String, Int64) -> Void
    private let fm = FileManager.default
    private let bufferSize = 1024 * 1024

    init(release: Release, cache: URL, baseURL: URL, stop: StopSignal, installedModels: [URL] = [],
         report: @escaping (String, Int64) -> Void) {
        self.release = release
        self.cache = cache
        self.baseURL = baseURL
        self.installedModels = installedModels
        self.stop = stop
        self.report = report
    }

    private func openCache(_ url: URL) throws -> FileHandle {
        let fd = open(url.path, O_RDWR | O_CREAT | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw InstallError("无法写入下载缓存，请检查文件权限和磁盘空间。") }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == getuid(), info.st_nlink == 1 else {
            close(fd)
            throw InstallError("缓存位置包含无效文件。")
        }
        return FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    }

    private func checkSpace(_ inputs: [Asset], extra: Int64) throws {
        // 续传时已写的分卷已经计入磁盘占用，不能再次计入所需可用空间。
        let needed = inputs.reduce(extra) { bytes, input in
            let path = cache.appendingPathComponent(input.name + ".partial")
            let info = try? fm.attributesOfItem(atPath: path.path)
            let current = (info?[.size] as? NSNumber)?.int64Value ?? 0
            return bytes + max(0, input.bytes - current)
        }
        let free = try cache.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        if let available = free.volumeAvailableCapacityForImportantUsage, available < needed {
            let gb = String(format: "%.1f", (Double(needed - available) / 1e8).rounded(.up) / 10)
            throw InstallError("磁盘空间不足，请再腾出约 \(gb) GB 后重试。")
        }
    }

    private func matches(_ file: FileHandle, _ asset: Asset) throws -> Bool {
        guard try file.seekToEnd() == asset.bytes else { return false }
        try file.seek(toOffset: 0)
        var sha = SHA256()
        while let data = try file.read(upToCount: bufferSize), !data.isEmpty {
            try stop.check()
            sha.update(data: data)
        }
        return sha.finalize().map { String(format: "%02x", $0) }.joined() == asset.sha256
    }

    private func copy(_ url: URL, to output: FileHandle, bytes: Int64, progress: (Int64) -> Void) throws {
        let attributes = try fm.attributesOfItem(atPath: url.path)
        guard attributes[.type] as? FileAttributeType == .typeRegular,
              (attributes[.size] as? NSNumber)?.int64Value == bytes else {
            throw InstallError("分卷大小不匹配，请检查所选文件夹。")
        }
        let input = try FileHandle(forReadingFrom: url)
        defer { try? input.close() }
        var n: Int64 = 0
        while let data = try input.read(upToCount: bufferSize), !data.isEmpty {
            try stop.check()
            n += Int64(data.count)
            guard n <= bytes else { throw InstallError("分卷大小发生变化。") }
            try output.write(contentsOf: data)
            progress(n)
        }
        if n != bytes { throw InstallError("分卷不完整。") }
    }

    private func download(_ asset: Asset, to output: FileHandle, prior: Int64,
                          progress: @escaping (Int64) -> Void) throws {
        let url = asset.url ?? baseURL.appendingPathComponent(asset.name)
        if asset.url != nil && !(url.scheme == "https" && url.host == "www.modelscope.cn") {
            throw InstallError("模型地址无效。")
        }
        for attempt in 0..<3 {
            try stop.check()
            let offset = Int64(try output.seekToEnd())
            let request = Request(output: output, asset: asset, offset: offset, progress: progress)
            do {
                try request.run(url: url, stop: stop)
                return
            } catch let error as URLError where attempt < 2 {
                if Int64(try output.seekToEnd()) == asset.bytes { return }
                if error.code == .cancelled { throw error }
                report("连接中断，正在重试（\(attempt + 1)/2）", prior + Int64(try output.seekToEnd()))
                for _ in 0..<(5 << attempt) {
                    try stop.check()
                    Thread.sleep(forTimeInterval: 0.1)
                }
            }
        }
    }

    private func preparePart(_ asset: Asset, count: String, prior: Int64, local: URL?) throws -> URL {
        let url = cache.appendingPathComponent(asset.name + ".partial")
        let output = try openCache(url)
        defer { try? output.close() }
        report("检查缓存 · " + count, prior)
        if try matches(output, asset) { return url }
        if local == nil, let file = try reusableModel(asset) {
            report("复用本机模型 · " + count, prior + asset.bytes)
            return file
        }
        if try output.seekToEnd() >= asset.bytes { try output.truncate(atOffset: 0) }
        if let local {
            let source = local.appendingPathComponent(asset.name)
            guard let type = try? fm.attributesOfItem(atPath: source.path)[.type] as? FileAttributeType,
                  type == .typeRegular, let file = try? FileHandle(forReadingFrom: source) else {
                throw InstallError("请检查本地文件夹，缺少 " + asset.name)
            }
            defer { try? file.close() }
            // 先验证用户选择的文件。选错目录或同名旧版时不能清掉已有下载断点。
            guard try matches(file, asset) else {
                throw InstallError("本地文件与此版本不符，已保留下载进度。")
            }
            try output.truncate(atOffset: 0)
            try copy(source, to: output, bytes: asset.bytes) {
                report("读取本地文件 · " + count, prior + $0)
            }
        } else {
            try download(asset, to: output, prior: prior) { [report] in report("正在下载 · " + count, prior + $0) }
        }
        report("正在校验 · " + count, prior + asset.bytes)
        guard try matches(output, asset) else {
            try output.truncate(atOffset: 0)
            throw InstallError("\(count) 校验失败。请重试或重新获取该分卷。")
        }
        return url
    }

    private func reusableModel(_ asset: Asset) throws -> URL? {
        guard let name = asset.target, !name.hasPrefix("/"), !name.split(separator: "/").contains("..") else {
            return nil
        }
        for root in installedModels {
            let path = root.appendingPathComponent(name)
            guard path.resolvingSymlinksInPath().path == root.resolvingSymlinksInPath().appendingPathComponent(name).path,
                  let type = try? fm.attributesOfItem(atPath: path.path)[.type] as? FileAttributeType,
                  type == .typeRegular, let file = try? FileHandle(forReadingFrom: path) else { continue }
            defer { try? file.close() }
            let valid = (try? matches(file, asset)) == true
            try stop.check()
            if valid { return path }
        }
        return nil
    }

    func prepare(local: URL?, components: Bool = false) throws -> URL {
        try fm.createDirectory(at: cache, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        for dir in [cache, cache.deletingLastPathComponent()] {
            let attributes = try fm.attributesOfItem(atPath: dir.path)
            guard attributes[.type] as? FileAttributeType == .typeDirectory else {
                throw InstallError("缓存目录不能是链接。")
            }
        }
        let lock = try openCache(cache.appendingPathComponent("transfer.lock"))
        defer { try? lock.close() }
        guard flock(lock.fileDescriptor, LOCK_EX | LOCK_NB) == 0 else {
            throw InstallError("另一份安装器正在准备文件，请先完成或关闭它。")
        }
        if components { return try prepareApplication(local: local) }
        return try prepareImage(local: local)
    }

    private func prepareImage(local: URL?) throws -> URL {
        let image = release.image
        let final = cache.appendingPathComponent(image.name)
        report("检查已有镜像", 0)
        if fm.fileExists(atPath: final.path) {
            let previous = try openCache(final)
            defer { try? previous.close() }
            if try matches(previous, image) { try stop.check(); return final }
            try fm.removeItem(at: final)
        }
        let building = cache.appendingPathComponent(image.name + ".joining")
        let output = try openCache(building)
        defer { try? output.close(); try? fm.removeItem(at: building) }
        try output.truncate(atOffset: 0)
        try checkSpace(release.macos, extra: image.bytes)
        var parts = [URL]()
        var done: Int64 = 0
        for (index, asset) in release.macos.enumerated() {
            try stop.check()
            let count = "第 \(index + 1)/\(release.macos.count) 卷"
            parts.append(try preparePart(asset, count: count, prior: done, local: local))
            done += asset.bytes
        }
        done = 0
        for (part, asset) in zip(parts, release.macos) {
            try copy(part, to: output, bytes: asset.bytes) { report("正在合并镜像", done + $0) }
            done += asset.bytes
        }
        report("核对完整镜像的 SHA-256", image.bytes)
        guard try matches(output, image) else {
            throw InstallError("完整镜像校验失败，未打开。请检查分卷后重试。")
        }
        try output.synchronize()
        try output.close()
        try stop.check()
        try fm.moveItem(at: building, to: final)
        for part in parts { try? fm.removeItem(at: part) }
        return final
    }
}

// 在缓存中的独立目录还原应用，所有签名检查完成前不向访达交付，也不触碰已安装的副本。
private extension Transfer {
    func run(_ program: String, _ arguments: [String]) throws -> Bool {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: program)
        process.arguments = arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        while process.isRunning {
            if stop.cancelled {
                process.terminate()
                process.waitUntilExit()
                throw CancellationError()
            }
            Thread.sleep(forTimeInterval: 0.1)
        }
        return process.terminationStatus == 0
    }

    func validApp(_ app: URL, _ executable: Asset) throws -> Bool {
        // 本地签名没有开发者身份。再比对入口二进制的固定摘要，避免接受另一份重新签名的缓存。
        let path = app.appendingPathComponent("Contents/MacOS/NearMate")
        guard path.resolvingSymlinksInPath().path == app.deletingLastPathComponent()
            .resolvingSymlinksInPath().appendingPathComponent("NearMate.app/Contents/MacOS/NearMate").path,
            let file = try? FileHandle(forReadingFrom: path) else { return false }
        defer { try? file.close() }
        guard try matches(file, executable) else { return false }
        return try run("/usr/bin/codesign", ["--verify", "--strict", "--deep", app.path])
    }

    func prepareApplication(local: URL?) throws -> URL {
        guard let core = release.core, let executable = release.executable,
              let models = release.models, !models.isEmpty else {
            throw InstallError("组件清单缺失，请选用完整包。")
        }
        let folder = cache.appendingPathComponent("安装 NearMate", isDirectory: true)
        let previous = folder.appendingPathComponent("NearMate.app")
        report("检查本地应用", 0)
        if fm.fileExists(atPath: folder.path) {
            let type = try fm.attributesOfItem(atPath: folder.path)[.type] as? FileAttributeType
            guard type == .typeDirectory else { throw InstallError("应用缓存位置无效。") }
            let link = try? fm.destinationOfSymbolicLink(atPath: folder.appendingPathComponent("Applications").path)
            if link == "/Applications", try validApp(previous, executable) { return folder }
            // 缓存可能被手动移动或修改。保留原目录，在新位置重建。
            try fm.moveItem(at: folder, to: cache.appendingPathComponent("previous-" + UUID().uuidString))
        }
        try checkSpace([core] + models, extra: 4_500_000_000)
        let archive = try preparePart(core, count: local == nil ? "GitHub 程序组件" : "程序组件",
                                      prior: 0, local: local)
        var inputs = [URL]()
        var done = core.bytes
        for (index, file) in models.enumerated() {
            try stop.check()
            let count = "魔搭模型 \(index + 1)/\(models.count)"
            inputs.append(try preparePart(file, count: count, prior: done, local: nil))
            done += file.bytes
        }

        let staging = cache.appendingPathComponent(".building-" + UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: staging, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: staging) }
        let app = staging.appendingPathComponent("NearMate.app", isDirectory: true)
        report("正在组装应用", done)
        guard try run("/usr/bin/ditto", ["-x", "-k", "--qtn", archive.path, app.path]) else {
            throw InstallError("组件解压失败，请检查磁盘空间或选用完整包。")
        }
        let ckpt = app.appendingPathComponent("Contents/Resources/runtime/backend/ckpt", isDirectory: true)
        for (file, source) in zip(models, inputs) {
            try stop.check()
            guard let name = file.target, !name.hasPrefix("/"), !name.split(separator: "/").contains("..") else {
                throw InstallError("模型目标路径无效。")
            }
            let target = ckpt.appendingPathComponent(name)
            try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            guard target.deletingLastPathComponent().resolvingSymlinksInPath().path.hasPrefix(
                app.resolvingSymlinksInPath().path + "/Contents/Resources/runtime/backend/ckpt") else {
                throw InstallError("模型路径超出应用目录。")
            }
            try fm.copyItem(at: source, to: target)
        }
        if let quarantine = try archive.resourceValues(forKeys: [.quarantinePropertiesKey]).quarantineProperties {
            try (app as NSURL).setResourceValue(quarantine, forKey: .quarantinePropertiesKey)
        }
        report("验证应用签名与资源", done)
        guard try validApp(app, executable) else {
            throw InstallError("应用完整性校验失败，未打开。可选择完整包重试。")
        }
        try stop.check()
        try fm.createSymbolicLink(atPath: staging.appendingPathComponent("Applications").path,
                                  withDestinationPath: "/Applications")
        try fm.moveItem(at: staging, to: folder)
        // inputs 也可能指向已安装的应用。只清理本次清单在安装器私有缓存中的临时文件。
        for file in models + [core] {
            try? fm.removeItem(at: cache.appendingPathComponent(file.name + ".partial"))
        }
        return folder
    }
}
