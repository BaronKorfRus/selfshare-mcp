import Foundation
import Testing
@testable import ShareAgent

let fixture = Data("\0\0\0\u{18}ftypisom\0\0\0\0isommp42".utf8)
let sampleKey = ["abcd1234efgh56", "78ijkl9012mnop", "3456qrst7890uv", "wx1234yzab5678"].joined()
let sampleHash = "754ed2f212d495ae30ef2f68f8ab18b0ab162ce669f768373d79f72f1ba3c3bd"
let sampleDate = Date(timeIntervalSince1970: 1767225600)
let sampleHeader = """
PUT /share/KEY.mp4 HTTP/1.1
Host: 127.0.0.1:18765
Content-Type: video/mp4
Content-Length: 24
X-Amz-Date: 20260101T000000Z
X-Amz-Content-Sha256: HASH
Authorization: AWS4-HMAC-SHA256 Credential=test/20260101/auto/s3/aws4_request, SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date, Signature=e98f66347a4c651aa3df511ef67750a252715cd9f65e4b79304b8129326fbf0b
""".replacingOccurrences(of: "KEY", with: sampleKey).replacingOccurrences(of: "HASH", with: sampleHash)
    .replacingOccurrences(of: "\n", with: "\r\n")

class LocalReceiverTests {
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    deinit { try? FileManager.default.removeItem(at: dir) }
    func receiver() throws -> LocalReceiver {
        LocalReceiver(queue: try Queue(root: dir), access: "test", secret: "dummy",
                      now: { sampleDate }, checkVideo: { $0.pathExtension == "mp4" }, reserve: { _, _ in "job" })
    }
    func put(_ header: String = sampleHeader, _ body: Data = fixture) -> LocalPut {
        LocalPut(header: header, read: { _ in body })
    }
    @Test func testSignedPut() async throws {
        let receipt = try #require(await receiver().receive(put()))
        #expect(receipt.job == "job")
    }
    func reject(_ request: LocalPut) async throws {
        let target = try receiver()
        do { _ = try await target.receive(request); Issue.record("unexpected success") } catch is AgentError {}
    }
    @Test func testRejectUnsafeName() async throws {
        for (old, new) in [(sampleKey,"capture"),("share/","another/"),("127.0.0.1","example.com"),
                           ("Length: 24","Length: 25"),("20260101","20240101"),("video/mp4","image/png"),
                           ("Signature=","Signature=0")] {
            try await reject(put(sampleHeader.replacingOccurrences(of: old, with: new)))
        }
    }
    @Test func testRejectImageUpload() async throws {
        for mime in ["image/png","image/jpeg","image/gif"] {
            try await reject(put(sampleHeader.replacingOccurrences(of: "video/mp4", with: mime)))
        }
        let disguised = Data([137,80,78,71] + Array(repeating: 0, count: 20))
        try await reject(put(sampleHeader, disguised))
        let items = try await Queue(root: dir).list()
        #expect(items.isEmpty)
    }
    @Test func testSignedMacShotProbe() async throws {
        let header = sampleHeader.replacingOccurrences(of: "/share/"+sampleKey+".mp4", with: "/share/.macshot_test_01234567.txt")
            .replacingOccurrences(of: "video/mp4", with: "text/plain")
            .replacingOccurrences(of: "Length: 24", with: "Length: 23")
            .replacingOccurrences(of: sampleHash, with: "1f8bb4d274880a829b27b8cea51bbe1848c6cac3c59c08e67a98e4b7c2e369ab")
            .replacingOccurrences(of: "Signature=[a-f0-9]+", with: "Signature=4daa4b4b533e769cd57ff5ca85ff89e3c1e36b4785c1ad4fe83d7141fdfec9c1", options: .regularExpression)
        let result = try await receiver().receive(put(header, Data("macshot connection test".utf8)))
        #expect(result == nil)
        try await reject(put(header, Data(repeating: 0, count: 23)))
        let items = try await Queue(root: dir).list()
        #expect(items.isEmpty)
    }
    @Test func testReplay() async throws {
        _ = try await receiver().receive(put())
        try await reject(put())
    }
    @Test func testWrongHash() async throws {
        try await reject(put(sampleHeader, Data(repeating: 1, count: 24)))
    }
}
