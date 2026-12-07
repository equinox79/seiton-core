// swift-tools-version:6.0
// seiton-fm：Apple Intelligence（Foundation Models、オンデバイス）を Seiton-core から呼ぶための補助コマンド（#31）。
// 標準入力の JSON 1つ → 標準出力の JSON 1つ。やりとりの形は README.md。
import PackageDescription

let package = Package(
    name: "seiton-fm",
    platforms: [.macOS("26.0")],
    targets: [
        .executableTarget(name: "seiton-fm", path: "Sources/seiton-fm")
    ],
    swiftLanguageModes: [.v5]
)
