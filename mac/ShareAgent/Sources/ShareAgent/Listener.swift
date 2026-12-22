import Foundation
import Network

// Mutable connection count is confined to the serial io queue.
final class Listener: @unchecked Sendable {
    private let listener: NWListener
    private let io = DispatchQueue(label: "ShareAgent.loopback")
    private var active = 0

    init(receiver: LocalReceiver, report: @escaping (String) -> Void) throws {
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: 18765)
        parameters.requiredInterfaceType = .loopback
        listener = try NWListener(using: parameters)
        listener.stateUpdateHandler = {
            switch $0 {
            case .ready: report("Приём включён")
            case .failed: report("Порт недоступен")
            default: break
            }
        }
        listener.newConnectionHandler = { [weak self] connection in
            guard let self, self.active < 2 else { connection.cancel(); return }
            self.active += 1
            connection.start(queue: self.io)
            let timeout = DispatchWorkItem { connection.cancel() }
            self.io.asyncAfter(deadline: .now() + 180, execute: timeout)
            Task {
                await RequestReader(connection).serve(receiver)
                timeout.cancel()
                connection.cancel()
                self.io.async { self.active -= 1 }
            }
        }
        listener.start(queue: io)
    }
    deinit { listener.cancel() }
}

private final class RequestReader {
    let connection: NWConnection
    var buffer = Data()
    init(_ connection: NWConnection) { self.connection = connection }

    func receive(_ limit: Int) async throws -> Data {
        try await withCheckedThrowingContinuation { continuation in
            connection.receive(minimumIncompleteLength: 1, maximumLength: limit) { data, _, _, error in
                if let data, !data.isEmpty, error == nil { continuation.resume(returning: data) }
                else { continuation.resume(throwing: AgentError.invalid) }
            }
        }
    }

    func send(_ text: String) async throws {
        try await withCheckedThrowingContinuation { (done: CheckedContinuation<Void, Error>) in
            connection.send(content: Data(text.utf8), completion: .contentProcessed { error in
                if let error { done.resume(throwing: error) } else { done.resume() }
            })
        }
    }

    func serve(_ receiver: LocalReceiver) async {
        var status = "200 OK"
        var message = ""
        do {
            let separator = Data("\r\n\r\n".utf8)
            while buffer.range(of: separator) == nil {
                guard buffer.count < 16384 else { throw AgentError.invalid }
                buffer.append(try await receive(16384 - buffer.count))
            }
            guard let end = buffer.range(of: separator),
                  let header = String(data: buffer[..<end.lowerBound], encoding: .ascii) else { throw AgentError.invalid }
            buffer.removeSubrange(..<end.upperBound)
            let receipt = try await receiver.receive(LocalPut(header: header, proceed: {
                try await self.send("HTTP/1.1 100 Continue\r\n\r\n")
            }, read: { count in
                if self.buffer.isEmpty { return try await self.receive(count) }
                defer { self.buffer = Data() }
                return self.buffer
            }))
            if let receipt { await receiver.queue.waitForBadge(receipt) }
        } catch AgentError.videoOnly {
            status = "415 Unsupported Media Type"
            message = "Share принимает только видео"
        } catch AgentError.invalid {
            status = "403 Forbidden"
            message = "Проверьте подпись, формат и имя записи"
        } catch AgentError.replay {
            status = "409 Conflict"
            message = "Имя уже использовано"
        } catch {
            status = "503 Service Unavailable"
            message = "Проверьте очередь Share и повторите загрузку"
        }
        let body = message.isEmpty ? "" : "<Error><Message>\(message)</Message></Error>"
        try? await send("HTTP/1.1 \(status)\r\nConnection: close\r\nContent-Type: application/xml; charset=utf-8\r\nContent-Length: \(body.utf8.count)\r\n\r\n\(body)")
    }
}
