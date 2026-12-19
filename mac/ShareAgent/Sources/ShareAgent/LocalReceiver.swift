import Foundation
import CryptoKit
import AVFoundation

extension Sequence where Element == UInt8 {
    var hex: String { map { String(format: "%02x", $0) }.joined() }
}

struct LocalPut {
    let header: String
    var proceed: () async throws -> Void = {}
    let read: (Int) async throws -> Data
}

struct LocalReceiver {
    let queue: Queue
    let access: String
    let secret: String
    var now: () -> Date = Date.init
    var checkVideo: (URL) async throws -> Bool = {
        try await !AVURLAsset(url: $0).loadTracks(withMediaType: .video).isEmpty
    }
    let reserve: (Receipt, String) async throws -> String

    private func verify(_ header: String) throws -> (String, Int, String, Bool) {
        let lines = header.components(separatedBy: "\r\n")
        var h: [String:String] = [:]
        for line in lines.dropFirst() {
            let pair = line.split(separator: ":", maxSplits: 1)
            guard pair.count == 2, pair[0].wholeMatch(of: #/[A-Za-z0-9-]+/#) != nil,
                  h.updateValue(pair[1].trimmingCharacters(in: .whitespaces), forKey: pair[0].lowercased()) == nil
            else { throw AgentError.invalid }
        }
        guard h["host"] == "127.0.0.1:18765", h["transfer-encoding"] == nil, h["x-amz-acl"] == nil,
              h["expect"] == nil || h["expect"]?.lowercased() == "100-continue" else { throw AgentError.invalid }
        let path: String
        let route: String
        if let match = lines[0].wholeMatch(of: #/PUT (/share/([a-z0-9]{56})\.mp4) HTTP/1\.1/#),
           Set(match.2).count >= 10, h["content-type"] == "video/mp4" {
            path = String(match.1)
            route = String(match.2)
        } else if let match = lines[0].wholeMatch(of: #/PUT (/share/\.macshot_test_[A-Fa-f0-9]{8}\.txt) HTTP/1\.1/#),
                  h["content-type"] == "text/plain" {
            path = String(match.1)
            route = ""
        } else { throw AgentError.videoOnly }
        guard let length = h["content-length"], let count = Int(length), length == String(count),
              (route.isEmpty ? count == Self.probe.count : (24...1073741824).contains(count)),
              let hash = h["x-amz-content-sha256"], hash.wholeMatch(of: #/[0-9a-f]{64}/#) != nil,
              let stamp = h["x-amz-date"], let auth = h["authorization"] else { throw AgentError.invalid }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = TimeZone(secondsFromGMT: 0)
        format.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        guard let date = format.date(from: stamp), format.string(from: date) == stamp,
              abs(date.timeIntervalSince(now())) <= 300 else { throw AgentError.invalid }

        let scope = stamp.prefix(8) + "/auto/s3/aws4_request"
        let names = ["content-type","host","x-amz-content-sha256","x-amz-date"]
        let signed = names.joined(separator: ";")
        let fields = names.map { $0 + ":" + h[$0]! + "\n" }.joined()
        let canonical = ["PUT", path, "", fields, signed, hash].joined(separator: "\n")
        let digest = SHA256.hash(data: Data(canonical.utf8)).hex
        let message = "AWS4-HMAC-SHA256\n\(stamp)\n\(scope)\n\(digest)"
        let key = scope.split(separator: "/").reduce(SymmetricKey(data: Data(("AWS4" + secret).utf8))) {
            SymmetricKey(data: Data(HMAC<SHA256>.authenticationCode(for: Data($1.utf8), using: $0)))
        }
        let prefix = "AWS4-HMAC-SHA256 Credential=\(access)/\(scope), SignedHeaders=\(signed), Signature="
        let signature = auth.dropFirst(prefix.count)
        guard auth.hasPrefix(prefix), signature.wholeMatch(of: #/[0-9a-f]{64}/#) != nil else { throw AgentError.invalid }
        let bytes = stride(from: 0, to: 64, by: 2).compactMap { UInt8(signature.dropFirst($0).prefix(2), radix: 16) }
        guard HMAC<SHA256>.isValidAuthenticationCode(Data(bytes), authenticating: Data(message.utf8), using: key)
        else { throw AgentError.invalid }
        return (route, count, hash, h["expect"] != nil)
    }

    private static let probe = Data("macshot connection test".utf8)

    func receive(_ request: LocalPut) async throws -> Receipt? {
        let (key, size, hash, proceed) = try verify(request.header)
        if proceed { try await request.proceed() }
        // MacShot sends this exact signed text as its connectivity check.
        // Never create a video, queue file or external request for it.
        if key.isEmpty {
            var bytes = Data()
            while bytes.count < size {
                let part = try await request.read(size - bytes.count)
                guard !part.isEmpty, part.count <= size - bytes.count else { throw AgentError.invalid }
                bytes.append(part)
            }
            guard bytes == Self.probe, SHA256.hash(data: bytes).hex == hash else { throw AgentError.invalid }
            return nil
        }
        let date = DateFormatter()
        date.locale = Locale(identifier: "ru_RU")
        date.timeZone = TimeZone(identifier: "Europe/Moscow")
        date.dateFormat = "dd.MM.yyyy HH:mm"
        let item = Receipt(id: UUID(), routeHash: SHA256.hash(data: Data(key.utf8)).hex,
                           size: size, sha256: hash, title: "Запись экрана " + date.string(from: now()))
        let temp = queue.file(item.id).deletingPathExtension().appendingPathExtension("part.mp4")
        guard FileManager.default.createFile(atPath: temp.path, contents: nil, attributes: [.posixPermissions: 0o600])
        else { throw AgentError.disk }
        defer { try? FileManager.default.removeItem(at: temp) }
        let output = try FileHandle(forWritingTo: temp)
        var digest = SHA256()
        var remaining = size
        var head = Data()
        while remaining > 0 {
            let part = try await request.read(min(remaining, 262144))
            guard !part.isEmpty, part.count <= remaining else { throw AgentError.invalid }
            head.append(part.prefix(12 - head.count))
            digest.update(data: part)
            try output.write(contentsOf: part)
            remaining -= part.count
        }
        try output.synchronize()
        try output.close()
        guard digest.finalize().hex == hash else { throw AgentError.invalid }
        guard head[4..<8] == Data("ftyp".utf8),
              ["isom","iso2","iso4","iso5","iso6","avc1","mp41","mp42","M4V "].contains(String(decoding: head.suffix(4), as: UTF8.self)),
              try await checkVideo(temp) else { throw AgentError.videoOnly }
        return try await queue.register(item, key: key, reserve: reserve)
    }
}
