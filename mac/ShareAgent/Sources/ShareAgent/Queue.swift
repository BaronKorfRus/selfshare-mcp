import Foundation
import SQLite3
import CryptoKit

enum AgentError: Error { case invalid, videoOnly, replay, busy, remote, disk, credentials }

struct Receipt: Codable {
    let id: UUID
    let routeHash: String
    let size: Int
    let sha256: String
    let title: String
    var job: String?
    var state = "pending"
    var notes: String?
    var terminal: Bool { ["ready", "cancelled"].contains(state) }
}

actor Queue {
    nonisolated let changes = AsyncStream<Void>.makeStream(bufferingPolicy: .bufferingNewest(1))
    nonisolated let root: URL
    private let db: OpaquePointer
    private var reserving = Set<String>()

    init(root: URL) throws {
        self.root = root
        let fs = FileManager.default
        try fs.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var connection: OpaquePointer?
        guard sqlite3_open(root.appendingPathComponent("queue.sqlite").path, &connection) == SQLITE_OK,
              let connection else { throw AgentError.disk }
        db = connection
        guard sqlite3_exec(connection, """
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, payload BLOB NOT NULL);
            """, nil, nil, nil) == SQLITE_OK else { throw AgentError.disk }
    }
    deinit { changes.continuation.finish(); sqlite3_close(db) }

    nonisolated func file(_ id: UUID) -> URL { root.appendingPathComponent(id.uuidString + ".mp4") }

    func list() throws -> [Receipt] {
        var stmt: OpaquePointer?
        defer { sqlite3_finalize(stmt) }
        guard sqlite3_prepare_v2(db, "SELECT payload FROM jobs ORDER BY rowid DESC", -1, &stmt, nil) == SQLITE_OK
        else { throw AgentError.disk }
        var result = [Receipt]()
        while true {
            let code = sqlite3_step(stmt)
            if code == SQLITE_DONE { return result }
            guard code == SQLITE_ROW, let bytes = sqlite3_column_blob(stmt, 0) else { throw AgentError.disk }
            let data = Data(bytes: bytes, count: Int(sqlite3_column_bytes(stmt, 0)))
            result.append(try JSONDecoder().decode(Receipt.self, from: data))
        }
    }

    private func save(_ item: Receipt) throws {
        var stmt: OpaquePointer?
        defer { sqlite3_finalize(stmt) }
        let sql = "INSERT INTO jobs VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload"
        let copy = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK,
              sqlite3_bind_text(stmt, 1, item.id.uuidString, -1, copy) == SQLITE_OK,
              try JSONEncoder().encode(item).withUnsafeBytes({
                  sqlite3_bind_blob(stmt, 2, $0.baseAddress, Int32($0.count), copy)
              }) == SQLITE_OK, sqlite3_step(stmt) == SQLITE_DONE else { throw AgentError.disk }
        changes.continuation.yield(())
    }

    func register(_ input: Receipt, key: String, reserve: (Receipt, String) async throws -> String) async throws -> Receipt {
        guard reserving.insert(input.routeHash).inserted else { throw AgentError.replay }
        defer { reserving.remove(input.routeHash) }
        let items = try list()
        var item = input
        if let prior = items.first(where: { $0.routeHash == input.routeHash }) {
            guard prior.state == "pending", prior.sha256 == input.sha256, prior.size == input.size
            else { throw AgentError.replay }
            item = prior
        } else {
            guard items.filter({ !$0.terminal }).count < 2 else { throw AgentError.busy }
            try save(item)
        }
        try FileManager.default.moveItem(at: file(input.id).deletingPathExtension().appendingPathExtension("part.mp4"), to: file(item.id))
        do {
            item.job = try await reserve(item, key)
            item.state = "accepted"
            if UserDefaults.standard.bool(forKey:"autoNotes") { item.notes = "queued" }
            try save(item)
            return item
        } catch {
            try? FileManager.default.removeItem(at: file(item.id))
            throw error
        }
    }

    func update(_ id: UUID, state: String) throws {
        guard var item = try list().first(where: { $0.id == id }), !item.terminal,
              !reserving.contains(item.routeHash) else { throw AgentError.invalid }
        item.state = state
        try save(item)
        if item.terminal { try cleanup() }
    }

    func notes(_ id: UUID, _ state: String) throws {
        guard var item = try list().first(where: { $0.id == id }), item.state == "ready"
        else { throw AgentError.invalid }
        item.notes = state
        try save(item)
    }

    // Only on startup or after terminal transitions. Never follow a user-provided path.
    func cleanup(startup: Bool = false) throws {
        let fs = FileManager.default
        let items = try list()
        if startup {
            for item in items where item.state == "ready" && ["queued","running"].contains(item.notes ?? "") {
                try notes(item.id, "retry")
            }
        }
        for item in items where item.terminal || (startup && item.job == nil) {
            let url = file(item.id)
            if fs.fileExists(atPath: url.path) { try fs.removeItem(at: url) }
        }
        if startup {
            for name in try fs.contentsOfDirectory(atPath: root.path) where name.hasSuffix(".part.mp4") {
                if let id = UUID(uuidString: String(name.dropLast(9))) {
                    try fs.removeItem(at: file(id).deletingPathExtension().appendingPathExtension("part.mp4"))
                }
            }
        }
    }
}
