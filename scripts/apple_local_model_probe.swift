// Synthetic-only probe for Apple's on-device Foundation Models SDK.
// This is not a production provider and must never be connected to conversation data or a DB.
// A client sandbox's network denial alone does not prove OS-service traffic is blocked.
// Provider selection and any real-data transmission require separate owner approval.
import Foundation

let unavailableMessage = "ローカルモデルを利用できません。"

enum ProbeResult {
    case generated(String)
    case unavailable(String)
}

#if canImport(FoundationModels)
import FoundationModels

@available(macOS 26.0, *)
func generate(_ prompt: String) async -> ProbeResult {
    guard case .available = SystemLanguageModel.default.availability else {
        return .unavailable(unavailableMessage)
    }
    do {
        let session = LanguageModelSession()
        let response = try await session.respond(to: prompt)
        return .generated(response.content)
    } catch {
        // Includes modelNotReady and all SDK failures; never return diagnostics or partial content.
        return .unavailable(unavailableMessage)
    }
}
#else
func generate(_ prompt: String) async -> ProbeResult {
    return .unavailable(unavailableMessage)
}
#endif

// Deliberately fixed synthetic input: no arguments, stdin, filesystem, or database access.
@main
struct SyntheticProbe {
    static func main() async {
        let syntheticPrompt = "合成データのみ: 架空の会話から短い要約を作成してください。"
        let result: ProbeResult
        #if canImport(FoundationModels)
        if #available(macOS 26.0, *) {
            result = await generate(syntheticPrompt)
        } else {
            result = .unavailable(unavailableMessage)
        }
        #else
        result = await generate(syntheticPrompt)
        #endif
        switch result {
        case .generated(let text): print(text)
        case .unavailable(let message): fputs(message + "\n", stderr); exit(1)
        }
    }
}
