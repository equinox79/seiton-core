// seiton-fm：Apple Intelligence（Foundation Models、オンデバイス）で 1 件を判定する補助コマンド（#31）。
//
//   seiton-fm --check   → {"available": true|false, "reason": "...", "version": 1}
//   seiton-fm < 要求.json → {"content": "<判定の JSON 文字列>"} または {"error": {"code", "message"}}
//
// 要求：{"version": 1, "instructions": システムプロンプト, "shots": [{"user", "assistant"}],
//        "prompt": 問い合わせ文, "schema": JSON スキーマ（object・enum・string・boolean・number・integer）,
//        "temperature": 数}
// 失敗も JSON で返す（終了コードは 0）。要求が読めないときだけ終了コード 2。
// 推論は端末の中だけで行い、外へは何も送らない。
import Foundation
import FoundationModels

let protocolVersion = 1

func emit(_ object: [String: Any]) -> Never {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [])) ?? Data("{}".utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
    exit(0)
}

func fail(_ code: String, _ message: String) -> Never {
    emit(["error": ["code": code, "message": message]])
}

func badRequest(_ message: String) -> Never {
    FileHandle.standardError.write(Data("seiton-fm: \(message)\n".utf8))
    exit(2)
}

func availability() -> (Bool, String) {
    switch SystemLanguageModel.default.availability {
    case .available:
        return (true, "")
    case .unavailable(let reason):
        return (false, String(describing: reason))
    @unknown default:
        return (false, "unknown")
    }
}

enum SchemaError: Error, CustomStringConvertible {
    case unsupported(String)
    var description: String {
        switch self {
        case .unsupported(let t): return "unsupported schema type: \(t)"
        }
    }
}

/// JSON スキーマ（Seiton-core が使う範囲）→ DynamicGenerationSchema。
/// プロパティの順は required の順（JSONSerialization は辞書の順を保たないため）。
func dynamicSchema(_ name: String, _ s: [String: Any]) throws -> DynamicGenerationSchema {
    let description = s["description"] as? String
    if let choices = s["enum"] as? [String] {
        return DynamicGenerationSchema(name: name, description: description, anyOf: choices)
    }
    switch s["type"] as? String {
    case "object":
        let props = s["properties"] as? [String: Any] ?? [:]
        let required = s["required"] as? [String] ?? []
        let order = required + props.keys.filter { !required.contains($0) }.sorted()
        let properties = try order.map { key -> DynamicGenerationSchema.Property in
            let sub = props[key] as? [String: Any] ?? [:]
            return DynamicGenerationSchema.Property(
                name: key,
                description: sub["description"] as? String,
                schema: try dynamicSchema(name + "_" + key, sub),
                isOptional: !required.contains(key)
            )
        }
        return DynamicGenerationSchema(name: name, description: description, properties: properties)
    case "string":
        return DynamicGenerationSchema(type: String.self)
    case "boolean":
        return DynamicGenerationSchema(type: Bool.self)
    case "number":
        return DynamicGenerationSchema(type: Double.self)
    case "integer":
        return DynamicGenerationSchema(type: Int.self)
    default:
        throw SchemaError.unsupported(String(describing: s["type"] ?? "nil"))
    }
}

/// few-shot は会話の履歴ではなく、指示の後ろに例として並べる（オンデバイスのモデルは文脈が短いので、
/// 入りきらないときは例を減らしてやり直す）。
func instructionsText(_ base: String, _ shots: [(String, String)]) -> String {
    if shots.isEmpty {
        return base
    }
    var text = base + "\n\n# Examples"
    for (i, shot) in shots.enumerated() {
        text += "\n\n## Example \(i + 1)\nInput:\n\(shot.0)\nOutput:\n\(shot.1)"
    }
    return text
}

// ---------- 本体 ----------

let args = CommandLine.arguments.dropFirst()
if args.contains("--version") {
    emit(["version": protocolVersion])
}
if args.contains("--check") {
    let (ok, reason) = availability()
    emit(["available": ok, "reason": reason, "version": protocolVersion])
}

let input = FileHandle.standardInput.readDataToEndOfFile()
guard let request = (try? JSONSerialization.jsonObject(with: input)) as? [String: Any] else {
    badRequest("the request on stdin is not a JSON object")
}
guard (request["version"] as? Int) == protocolVersion else {
    badRequest("unsupported protocol version: \(String(describing: request["version"]))")
}
let base = request["instructions"] as? String ?? ""
let prompt = request["prompt"] as? String ?? ""
let shots: [(String, String)] = (request["shots"] as? [[String: Any]] ?? []).map {
    ($0["user"] as? String ?? "", $0["assistant"] as? String ?? "")
}
let temperature = (request["temperature"] as? NSNumber)?.doubleValue

let (ok, reason) = availability()
if !ok {
    fail("unavailable", reason)
}

let schema: GenerationSchema
do {
    let root = try dynamicSchema("classification", request["schema"] as? [String: Any] ?? [:])
    schema = try GenerationSchema(root: root, dependencies: [])
} catch {
    fail("schema", String(describing: error))
}

var useShots = shots.count
while true {
    let session = LanguageModelSession(
        model: SystemLanguageModel.default,
        instructions: instructionsText(base, Array(shots.prefix(useShots)))
    )
    do {
        let response = try await session.respond(
            to: prompt, schema: schema, options: GenerationOptions(temperature: temperature))
        emit(["content": response.content.jsonString, "shots": useShots])
    } catch let error as LanguageModelSession.GenerationError {
        if case .exceededContextWindowSize(_) = error, useShots > 0 {
            useShots /= 2
            continue
        }
        fail("generation", String(describing: error))
    } catch {
        fail("generation", String(describing: error))
    }
}
