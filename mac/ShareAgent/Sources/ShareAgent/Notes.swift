import Foundation
import CryptoKit

/// Only the local process sees the file. The editor never receives a Share credential.
enum Notes {
    static let path = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    static func prepare(_ file: FileHandle, sha256: String, process: Process,
                        badge: @Sendable (Data) async -> Void) async throws -> String {
        defer { try? file.close() }
        var digest = SHA256()
        while let block = try file.read(upToCount: 1048576), !block.isEmpty {
            try Task.checkCancellation()
            digest.update(data: block)
        }
        guard digest.finalize().hex == sha256,
              let helper = Bundle.main.url(forResource: "video_notes", withExtension: "mjs")
        else { throw AgentError.invalid }
        try file.seek(toOffset: 0)
        let pipe = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = ["node", helper.path, "--progressive"]
        process.environment = ["PATH":path, "HOME":NSHomeDirectory(), "LANG":"en_US.UTF-8"]
        process.currentDirectoryURL = FileManager.default.temporaryDirectory
        process.standardInput = file
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        try Task.checkCancellation()
        try process.run()
        return try await withTaskCancellationHandler {
            // Optional single JSON line for the card, followed by full JSON ending at EOF.
            var bytes = Data()
            while true {
                let part = pipe.fileHandleForReading.availableData
                if part.isEmpty { break }
                bytes.append(part)
                if let end = bytes.firstIndex(of: 10) {
                    let card = Data(bytes[..<end])
                    bytes.removeSubrange(...end)
                    await badge(card)
                    bytes.append(try pipe.fileHandleForReading.readToEnd() ?? Data())
                    break
                }
            }
            process.waitUntilExit()
            try Task.checkCancellation()
            guard process.terminationStatus == 0, bytes.count <= 1200000,
                  (try JSONSerialization.jsonObject(with: bytes)) is [String:Any],
                  let text = String(data: bytes, encoding: .utf8) else { throw AgentError.invalid }
            return text
        } onCancel: {
            if process.isRunning { process.terminate() }
        }
    }

    // Keep requests below 16 KiB even for escaped Unicode. Never split a scalar.
    static func chunks(_ text: String) -> [String] {
        var result: [String] = []
        var part = ""
        var count = 0
        for scalar in text.unicodeScalars {
            count += 1
            part.unicodeScalars.append(scalar)
            if part.utf8.count >= 4800 || count >= 2500 {
                count = 0
                result.append(part)
                part = ""
            }
        }
        if !part.isEmpty { result.append(part) }
        return result
    }
}

extension Uploader {
    func publishBadge(_ data: Data, job: String) async throws -> Bool {
        guard let fields = try JSONSerialization.jsonObject(with: data) as? [String:Any],
              let title = fields["title"] as? String, let description = fields["description"] as? String
        else { throw AgentError.invalid }
        var request = URLRequest(url: URL(string: "https://share.example.org/v1/video")!, timeoutInterval: 4)
        request.httpMethod = "POST"
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: [
            "job_id":job, "action":"badge", "title":title, "description":description
        ])
        let (body, response) = try await session.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200,
              let reply = try JSONSerialization.jsonObject(with: body) as? [String:Any]
        else { throw AgentError.remote }
        return reply["saved"] as? Bool == true
    }

    func publishNotes(_ text: String, job: String, revision: String) async throws {
        let chunks = Notes.chunks(text)
        guard (1...160).contains(chunks.count) else { throw AgentError.invalid }
        for (i, chunk) in chunks.enumerated() {
            try Task.checkCancellation()
            var request = URLRequest(url: URL(string: "https://share.example.org/v1/video")!)
            request.httpMethod = "POST"
            request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            let final = i == chunks.count-1
            let fields: [String:Any] = ["job_id":job, "action":"notes", "part":i,
                                        "revision":revision, "chunk":chunk, "final":final]
            request.httpBody = try JSONSerialization.data(withJSONObject: fields)
            guard (request.httpBody?.count ?? 0) <= 16384 else { throw AgentError.invalid }
            let (body, response) = try await session.data(for: request)
            guard (response as? HTTPURLResponse)?.statusCode == 200,
                  let reply = try JSONSerialization.jsonObject(with: body) as? [String:Any]
            else { throw AgentError.remote }
            if reply["saved"] as? Bool == true { return }
            guard !final, reply["next_part"] as? Int == i+1 else { throw AgentError.remote }
        }
    }
}
