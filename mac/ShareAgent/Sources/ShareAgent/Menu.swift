import SwiftUI
import UniformTypeIdentifiers
import ServiceManagement
import Security

struct Credentials: Codable {
    var access = ""
    var secret = ""
    var token = ""

    static let query: [String:Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "org.selfshare.ShareAgent",
        kSecAttrAccount as String: "macshot"
    ]
    static func load() throws -> Credentials {
        var request = query
        request[kSecReturnData as String] = true
        var result: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { throw AgentError.credentials }
        return try JSONDecoder().decode(Self.self, from: data)
    }

    func save() throws {
        guard !access.isEmpty, secret.count >= 32, !token.isEmpty,
              [access,secret,token].allSatisfy({ $0.utf8.allSatisfy { (33...126).contains($0) } })
        else { throw AgentError.credentials }
        let value = [kSecValueData as String: try JSONEncoder().encode(self)]
        var result = SecItemUpdate(Self.query as CFDictionary, value as CFDictionary)
        if result == errSecItemNotFound {
            var entry = Self.query
            entry[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            entry[kSecValueData as String] = value[kSecValueData as String]
            result = SecItemAdd(entry as CFDictionary, nil)
        }
        guard result == errSecSuccess else { throw AgentError.credentials }
    }
}

@MainActor final class Agent: ObservableObject {
    @Published var status = "Введите ключи"
    @Published var items = [Receipt]()
    @Published var progress = [UUID:Int]()
    @Published var login = SMAppService.mainApp.status == .enabled
    @Published var keys = Credentials()
    @Published var editing = false
    @Published var automatic = Receipt.automatic
    private var noteTasks = [UUID:Task<Void,Never>]()
    private var listener: Listener?
    private var queue: Queue?
    var queueAvailable: Bool { queue != nil }
    private var uploader: Uploader?
    private var tasks = [UUID:Task<Void,Never>]()
    private var delays = [UUID:Int]()
    private var next = [UUID:Date]()

    init() {
        if let keys = try? Credentials.load() { start(keys) }
    }

    func copyLocalKey() {
        guard let keys = try? Credentials.load() else { return }
        let board = NSPasteboard.general
        board.clearContents()
        board.setString(keys.secret, forType: .string)
        board.setData(Data(), forType: .init("org.nspasteboard.ConcealedType"))
        board.setData(Data(), forType: .init("org.nspasteboard.TransientType"))
        let revision = board.changeCount
        DispatchQueue.main.asyncAfter(deadline: .now()+60) {
            if board.changeCount == revision { board.clearContents() }
        }
    }

    func start(_ keys: Credentials) {
        if UserDefaults.standard.bool(forKey:"needsPairing") {
            DispatchQueue.main.async {
                let alert = NSAlert()
                alert.messageText = "Подключить MacShot к Share"
                alert.informativeText = "Ключ доступа: share-macshot. Вставьте локальный секрет в поле S3. Буфер очистится через минуту."
                alert.addButton(withTitle:"Скопировать локальный секрет")
                alert.addButton(withTitle:"Позже")
                NSApp.activate(ignoringOtherApps: true)
                if alert.runModal() == .alertFirstButtonReturn {
                    self.copyLocalKey()
                    UserDefaults.standard.removeObject(forKey:"needsPairing")
                }
            }
        }

        Task {
            do {
                let root = URL.applicationSupportDirectory.appendingPathComponent("org.selfshare.ShareAgent")
                let storage = try Queue(root: root)
                try await storage.cleanup(startup: true)
                let remote = Uploader(token: keys.token)
                let target = LocalReceiver(queue: storage, access: keys.access, secret: keys.secret, reserve: remote.reserve)
                listener = try Listener(receiver: target) { message in
                    Task { @MainActor in self.status = message }
                }
                queue = storage
                uploader = remote
                try await refresh(storage, remote)
                for await _ in storage.changes.stream {
                    try await refresh(storage, remote)
                }
            } catch { status = "Ошибка очереди. Перезапустите агент" }
        }
    }

    private func refresh(_ queue: Queue, _ remote: Uploader) async throws {
        let rows = try await queue.list()
        items = rows.filter { !$0.terminal } + rows.filter { $0.terminal }.prefix(5)
        for item in items where !item.terminal && item.job != nil && tasks[item.id] == nil
            && next[item.id, default: .distantPast] <= Date() && !["review","error"].contains(item.state) {
            let id = item.id
            if item.notes == "queued", noteTasks[id] == nil {
                if automatic, let file = try? FileHandle(forReadingFrom: queue.file(id)) {
                    runNotes(item, file)
                } else {
                    try? await queue.notes(id, automatic ? "retry" : "cancelled")
                }
            }
            tasks[id] = Task {
                var delay = min(120, (delays[id] ?? 2) * 2)
                defer { tasks[id] = nil; progress[id] = nil }
                do {
                    let state = try await remote.step(item, file: queue.file(id)) { percent in
                        await MainActor.run { self.progress[id] = percent }
                    }
                    try Task.checkCancellation()
                    if state == "processing" { delay = 4 }
                    if ["cancelled","review","error"].contains(state) { cancelNotes(id) }
                    if item.state != state { try await queue.update(id, state: state) }
                    if ["ready","cancelled","review","error"].contains(state) {
                        delays[id] = nil
                        next[id] = nil
                        return
                    }
                } catch {
                    if Task.isCancelled { return }
                    try? await queue.update(id, state: "offline")
                }
                delays[id] = delay
                next[id] = Date().addingTimeInterval(Double(delay))
                Task {
                    try await Task.sleep(for: .seconds(delay))
                    queue.changes.continuation.yield(())
                }
            }
        }
    }

    func act(_ item: Receipt, cancel: Bool) {
        guard let queue, let uploader else { return }
        let id = item.id
        let running = tasks[id]
        running?.cancel()
        if cancel { cancelNotes(id) }
        Task {
            await running?.value
            defer { queue.changes.continuation.yield(()) }
            next[id] = .distantFuture
            do {
                if cancel && item.job != nil {
                    guard try await uploader.call("cancel", item).state == "cancelled" else { throw AgentError.remote }
                }
                try await queue.update(id, state: cancel ? "cancelled" : "accepted")
                delays[id] = nil
                next[id] = nil
            } catch {
                next[id] = nil
                status = "Действие не подтверждено"
            }
        }
    }

    func toggleNotes(_ on: Bool) {
        if on {
            let alert = NSAlert()
            alert.messageText = "Оформлять новые видео автоматически?"
            alert.informativeText = "GigaAM распознает речь на Mac. Фоновый Codex получит текст и использует лимиты аккаунта. Название и описание попадут в превью, а резюме и расшифровку увидят все зрители по ссылке. Старые ролики не изменятся."
            alert.addButton(withTitle:"Включить")
            alert.addButton(withTitle:"Отмена")
            guard alert.runModal() == .alertFirstButtonReturn else { return }
        } else {
            for task in noteTasks.values { task.cancel() }
        }
        automatic = on
        UserDefaults.standard.set(on, forKey:"autoNotes")
    }

    func retryNotes(_ item: Receipt) {
        let picker = NSOpenPanel()
        picker.message = "Выберите тот же MP4. Перед обработкой проверим совпадение файла."
        picker.allowedContentTypes = [.mpeg4Movie]
        guard picker.runModal() == .OK, let url = picker.url,
              let file = try? FileHandle(forReadingFrom:url) else { return }
        runNotes(item, file)
    }

    func cancelNotes(_ id: UUID) { noteTasks[id]?.cancel() }

    private func runNotes(_ item: Receipt, _ file: FileHandle) {
        let id = item.id
        guard let queue, let uploader, let job = item.job, noteTasks[id] == nil else { return }
        let task = Task {
            defer { noteTasks[id] = nil }
            do {
                try Task.checkCancellation()
                try await queue.notes(id, "running")
                let sendBadge: @Sendable (Data) async -> Void = { data in
                    guard !Task.isCancelled,
                          (try? await uploader.publishBadge(data, job:job)) == true else { return }
                    try? await queue.markBadge(id)
                }
                let text = try await Notes.prepare(file, sha256:item.sha256, process:Process(), badge:sendBadge)
                if try await queue.list().first(where: { $0.id == id })?.badgeReady != true {
                    await sendBadge(Data(text.utf8))
                }
                try await queue.notes(id, "waiting")
                try await queue.waitForVideo(id)
                try Task.checkCancellation()
                try await uploader.publishNotes(text, job:job, revision:id.uuidString.lowercased().replacingOccurrences(of:"-",with:""))
                try await queue.notes(id, "done")
            } catch {
                try? file.close()
                try? await queue.notes(id, Task.isCancelled ? "cancelled" : "retry")
            }
        }
        noteTasks[id] = task
    }

    func toggleLogin() {
        Task {
            do {
                if login { try await SMAppService.mainApp.unregister() }
                else { try SMAppService.mainApp.register() }
                login = SMAppService.mainApp.status == .enabled
                if SMAppService.mainApp.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
            } catch { status = "Проверьте объекты входа в настройках macOS" }
        }
    }
}

@main struct ShareAgentApp: App {
    init() {
        if CommandLine.arguments.dropFirst().first == "--provision" {
            // Pipe a new video_publish token from the local deployment CLI.
            // Never replace an already paired identity or print either secret.
            guard let token = readLine(), token.wholeMatch(of: #/[a-zA-Z0-9_-]{43}/#) != nil,
                  SecItemCopyMatching(Credentials.query as CFDictionary,nil) == errSecItemNotFound
            else { exit(2) }
            var random = [UInt8](repeating: 0, count: 32)
            guard SecRandomCopyBytes(kSecRandomDefault,random.count,&random) == errSecSuccess else { exit(3) }
            do {
                try Credentials(access:"share-macshot",secret:random.hex,token:token).save()
                guard try Credentials.load().token == token else { exit(4) }
                UserDefaults.standard.set(true,forKey:"needsPairing")
                UserDefaults.standard.synchronize()
                exit(0)
            } catch { exit(5) }
        }
    }
    @StateObject private var agent = Agent()
    private let labels = ["accepted":"Принято", "uploading":"Передача", "processing":"Обработка",
                          "ready":"Готово", "cancelled":"Отменено", "offline":"Повторим автоматически",
                          "error":"Ошибка", "pending":"Повторите Upload в MacShot", "review":"Нужна сверка"]

    var body: some Scene {
        MenuBarExtra("Share", systemImage: "video.badge.arrow.up") {
            VStack(alignment: .leading, spacing: 10) {
                Text(agent.status).font(.headline)
                Toggle("Оформлять видео автоматически", isOn: Binding(get: { agent.automatic }, set: { agent.toggleNotes($0) }))
                ForEach(agent.items.prefix(5), id: \.id) { item in
                    Divider()
                    Text(item.title)
                    if let percent = agent.progress[item.id] {
                        ProgressView(value: Double(percent), total: 100)
                    } else { Text(labels[item.state] ?? "Проверка").foregroundStyle(.secondary) }
                    if item.notes != nil {
                        switch item.notes {
                        case "queued", "running", "waiting":
                            if item.badgeReady == true { Text("Превью готово") }
                            Text(item.notes == "waiting" ? "Текст готов, ждём видео" : "GigaAM и Codex готовят текст")
                            Button("Отменить оформление") { agent.cancelNotes(item.id) }
                        case "retry" where item.state == "ready":
                            Text("Текст не добавлен. Проверьте исходник, модель и Codex.")
                            Button("Повторить с исходным MP4") { agent.retryNotes(item) }
                        case "done": Text("Текст опубликован")
                        default: EmptyView()
                        }
                    }
                    if !item.terminal {
                        HStack {
                            if item.state == "offline" {
                                Button("Повторить") { agent.act(item, cancel: false) }
                            }
                            Button("Отменить") { agent.act(item, cancel: true) }
                        }
                    }
                }
                Divider()
                if agent.editing {
                    TextField("Access Key ID", text: $agent.keys.access)
                    SecureField("Локальный секрет S3 (от 32 знаков)", text: $agent.keys.secret)
                    SecureField("Токен Share", text: $agent.keys.token)
                    Button("Сохранить в Связку ключей") {
                        do {
                            try agent.keys.save()
                            agent.editing = false
                            agent.keys = Credentials()
                            agent.status = "Перезапустите агент для применения"
                        } catch { agent.status = "Проверьте ключи и доступ к Связке ключей" }
                    }
                }
                if !agent.editing && agent.queueAvailable {
                    Button("Скопировать локальный секрет S3") { agent.copyLocalKey() }
                }
                Button(agent.editing ? "Закрыть" : "Настроить ключи") { agent.keys = Credentials(); agent.editing.toggle() }
                Toggle("Открывать при входе", isOn: Binding(get: { agent.login }, set: { _ in agent.toggleLogin() }))
                Button("Выйти") { NSApplication.shared.terminate(nil) }
            }.padding().frame(width: 300)
        }.menuBarExtraStyle(.window)
    }
}
