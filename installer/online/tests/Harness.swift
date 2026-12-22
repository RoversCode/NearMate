import Foundation

@main
struct Harness {
    static func main() throws {
        let a = CommandLine.arguments
        let data = try Data(contentsOf: URL(fileURLWithPath: a[1]))
        let release = try JSONDecoder().decode(Release.self, from: data)
        let stop = StopSignal()
        let limit = Int64(a[6])!
        let transfer = Transfer(release: release, cache: URL(fileURLWithPath: a[4]),
                                baseURL: URL(string: a[3])!, stop: stop,
                                installedModels: a.count > 8 ? [URL(fileURLWithPath: a[8])] : []) { phase, done in
            if phase.hasPrefix("复用本机模型") { print("reuse", done) }
            if limit > 0 && done >= limit { stop.cancel() }
        }
        do {
            let result = try transfer.prepare(local: a[5] == "-" ? nil : URL(fileURLWithPath: a[5]),
                                              components: a.count > 7 && a[7] == "models")
            print(result.path)
        } catch {
            print(error.localizedDescription)
            exit(stop.cancelled ? 2 : 1)
        }
    }
}
