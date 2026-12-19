import Foundation

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct Uploader {
    let token: String
    var session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForRequest = 30
        return URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
    }()

    struct Reply: Decodable {
        let state: String?
        let job_id: String?
        let upload_url: URL?
    }

    func call(_ action: String, _ item: Receipt, key: String? = nil) async throws -> Reply {
        var request = URLRequest(url: URL(string: "https://share.example.org/v1/video")!)
        request.httpMethod = "POST"
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        var fields: [String:Any] = ["action": action]
        if let key {
            fields["source"] = "macshot"
            fields["request_id"] = item.id.uuidString.lowercased()
            fields["title"] = item.title
            fields["size"] = item.size
            fields["mime"] = "video/mp4"
            fields["key"] = key
            fields["sha256"] = item.sha256
        } else {
            guard let job = item.job else { throw AgentError.invalid }
            fields["job_id"] = job
        }
        request.httpBody = try JSONSerialization.data(withJSONObject: fields)
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode)
        else { throw AgentError.remote }
        return try JSONDecoder().decode(Reply.self, from: data)
    }

    func reserve(_ item: Receipt, _ key: String) async throws -> String {
        let reply = try await call("begin", item, key: key)
        guard let job = reply.job_id, !job.isEmpty, let state = reply.state,
              ["accepted","uploading","processing","ready"].contains(state) else { throw AgentError.remote }
        return job
    }

    static func allowed(_ url: URL) -> Bool {
        guard url.scheme == "https", url.port == nil || url.port == 443,
              url.user == nil, url.password == nil, url.fragment == nil, url.query == nil || url.query?.wholeMatch(of: #/id=[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}/#) != nil,
              let host = url.host, host.wholeMatch(of: #/(?:[a-z0-9-]+-)?uploader(?:-[0-9]+)?\.kinescope\.io/#) != nil,
              let suffix = url.path(percentEncoded: true).wholeMatch(of: #/\/v2\/upload\/([a-fA-F0-9-]{36})/#)
        else { return false }
        return UUID(uuidString: String(suffix.1)) != nil
    }

    func transfer(_ url: URL, file: URL, size: Int, progress: (Int) async -> Void) async throws {
        guard Self.allowed(url) else { throw AgentError.remote }
        let input = try FileHandle(forReadingFrom: file)
        defer { try? input.close() }
        guard try input.seekToEnd() == size else { throw AgentError.disk }
        var request = URLRequest(url: url)
        request.setValue("1.0.0", forHTTPHeaderField: "Tus-Resumable")
        request.httpMethod = "HEAD"
        let (_, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, [200,204].contains(http.statusCode),
              http.value(forHTTPHeaderField: "Upload-Length") == String(size),
              var offset = Int(http.value(forHTTPHeaderField: "Upload-Offset") ?? ""),
              (0...size).contains(offset) else { throw AgentError.remote }
        try input.seek(toOffset: UInt64(offset))
        request.httpMethod = "PATCH"
        request.setValue("application/offset+octet-stream", forHTTPHeaderField: "Content-Type")
        while offset < size {
            try Task.checkCancellation()
            guard let chunk = try input.read(upToCount: min(size-offset, 4194304)), !chunk.isEmpty
            else { throw AgentError.disk }
            request.setValue(String(offset), forHTTPHeaderField: "Upload-Offset")
            let (_, result) = try await session.upload(for: request, from: chunk)
            offset += chunk.count
            guard let patch = result as? HTTPURLResponse, patch.statusCode == 204,
                  patch.value(forHTTPHeaderField: "Upload-Offset") == String(offset) else { throw AgentError.remote }
            await progress(offset * 100 / size)
        }
    }

    func step(_ item: Receipt, file: URL, progress: (Int) async -> Void) async throws -> String {
        guard let state = try await call("status", item).state else { throw AgentError.remote }
        if !["accepted","uploading"].contains(state) { return state }
        guard let url = try await call("ticket", item).upload_url else { throw AgentError.remote }
        try await transfer(url, file: file, size: item.size, progress: progress)
        try Task.checkCancellation()
        guard let final = try await call("finish", item).state else { throw AgentError.remote }
        return final
    }
}
