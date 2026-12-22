import Foundation
import Testing
@testable import ShareAgent

class QueueTests {
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    deinit { try? FileManager.default.removeItem(at: dir) }
    func enqueue(_ queue: Queue, fail: Bool = false) async throws -> Receipt {
        let receiver = LocalReceiver(queue: queue, access: "test", secret: "dummy",
                                     now: { sampleDate }, checkVideo: { _ in true }) { _, _ in
            if fail { throw AgentError.remote }
            return "job"
        }
        return try #require(await receiver.receive(LocalPut(header: sampleHeader, read: { _ in fixture })))
    }
    @Test func testEarlyBadgeAndBoundedWait() async throws {
        let queue = try Queue(root: dir)
        var item = try await enqueue(queue)
        item.notes = "queued"
        try await queue.notes(item.id, "running")
        let start = ContinuousClock.now
        await queue.waitForBadge(item, timeout: .milliseconds(100))
        #expect(ContinuousClock.now - start >= .milliseconds(90))
        try await queue.markBadge(item.id)
        try await queue.update(item.id, state: "processing")
        await queue.waitForBadge(item)
        let stored = try await queue.list().first
        #expect(stored?.badgeReady == true && stored?.notes == "running")
        try await queue.notes(item.id, "waiting")
        try await queue.cleanup(startup:true)
        #expect(try await queue.list().first?.notes == "queued")
        try await queue.notes(item.id, "waiting")
        try await queue.update(item.id, state: "ready")
        try await queue.waitForVideo(item.id)
        try await queue.notes(item.id, "done")
    }

    @Test func testSleepAndResume() async throws {
        let first = try await enqueue(Queue(root: dir))
        let restored = try await Queue(root: dir).list()
        #expect(first.id == restored.first?.id)
        #expect(restored.first?.job == "job")
    }
    @Test func testNoSuccessUntilReserved() async throws {
        let queue = try Queue(root: dir)
        do { _ = try await enqueue(queue, fail: true); Issue.record("unexpected success") } catch AgentError.remote {}
        let stored = try await queue.list()
        #expect(stored.first?.job == nil)
        let retry = try await enqueue(queue)
        #expect(stored.first?.id == retry.id)
    }
    @Test func testOriginalSurvivesCleanup() async throws {
        let queue = try Queue(root: dir)
        let original = dir.appendingPathComponent("original.mp4")
        try fixture.write(to: original)
        let receipt = try await enqueue(queue)
        try await queue.update(receipt.id, state: "ready")
        #expect(!FileManager.default.fileExists(atPath: queue.file(receipt.id).path))
        #expect(try Data(contentsOf: original) == fixture)
    }
}

@Test func noteChunksPreserveTextAndFitTransport() throws {
    let source = String(repeating: "тест 😀 / \" ", count: 3000)
    let parts = Notes.chunks(source)
    #expect(parts.joined() == source)
    for part in parts {
        let bytes = try JSONSerialization.data(withJSONObject: ["chunk":part])
        #expect(bytes.count < 16000)
        #expect(part.unicodeScalars.count <= 3000)
    }
}
