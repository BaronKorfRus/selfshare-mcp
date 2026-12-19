import Foundation
import Testing
@testable import ShareAgent

private let endpoint = URL(string: "https://eu-uploader-1.kinescope.io/v2/upload/00000000-0000-0000-0000-000000000001")!

private final class FakeTus: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        let head = request.httpMethod == "HEAD"
        let valid = request.url == endpoint && request.value(forHTTPHeaderField: "Authorization") == nil &&
            request.value(forHTTPHeaderField: "Tus-Resumable") == "1.0.0" &&
            (head || (request.httpMethod == "PATCH" && request.value(forHTTPHeaderField: "Upload-Offset") == "8"))
        let response = HTTPURLResponse(url: endpoint, statusCode: valid ? 204 : 400, httpVersion: nil,
                                       headerFields: ["Upload-Offset": head ? "8" : "24", "Upload-Length":"24"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocolDidFinishLoading(self)
    }
}

@Test func testTusResume() async throws {
    let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: file) }
    try fixture.write(to: file)
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [FakeTus.self]
    let api = Uploader(token: "dummy", session: URLSession(configuration: config))
    var done = 0
    try await api.transfer(endpoint, file: file, size: fixture.count) { done = $0 }
    #expect(done == 100)
}

@Test func testForbiddenTicket() {
    for host in ["uploader.kinescope.io.example.org","api.kinescope.io","localhost","user@uploader.kinescope.io"] {
        let url = URL(string: "https://" + host + endpoint.path)!
        #expect(!Uploader.allowed(url))
    }
}

@Test func testTicketQuery() {
    let url = endpoint.absoluteString + "?id=00000000-0000-0000-0000-000000000002"
    #expect(Uploader.allowed(URL(string: url)!))
    #expect(!Uploader.allowed(URL(string: url + "&other=1")!))
}
