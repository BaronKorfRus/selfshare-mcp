// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "ShareAgent", platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "ShareAgent"),
        .testTarget(name: "ShareAgentTests", dependencies: ["ShareAgent"])
    ]
)
