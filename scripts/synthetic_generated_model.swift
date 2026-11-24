// Template for a one-shot, synthetic-only Foundation Models invocation.
// The launcher replaces only SYNTHETIC_DIGEST_JSON with a validated JSON literal,
// compiles this in a private temporary directory, then runs it without arguments.
import Foundation
#if canImport(FoundationModels)
import FoundationModels
#endif

let digestJSON = SYNTHETIC_DIGEST_JSON
let unavailable = "ローカルモデルを利用できません。"

@main struct SyntheticGeneratedModel {
    static func main() async {
        guard let bytes = digestJSON.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: bytes) as? [String: Any],
              Set(object.keys) == Set(["goal", "attempts", "outcome", "key_correction", "failures", "reusable_learning", "evidence_refs", "missing_context"]),
              object["missing_context"] as? Bool == false,
              object["goal"] as? String == "違う。架空CLIの設定変更後は再起動の要否を確認する。",
              object["key_correction"] as? String == "違う。架空CLIの設定変更後は再起動の要否を確認する。",
              (object["evidence_refs"] as? [String])?.isEmpty == false else {
            fputs("合成 digest を検証できません。\n", stderr); exit(2)
        }
        #if canImport(FoundationModels)
        if #available(macOS 26.0, *), case .available = SystemLanguageModel.default.availability {
            do {
                let prompt = "合成データ限定。次の検証済みdigestから再利用可能なproject知識を1文作る。事実の追加は禁止。JSONや前置きなしで再利用知識の1文だけを返す。digest: \(digestJSON)"
                let answer = try await LanguageModelSession().respond(to: prompt).content
                print(answer)
                return
            } catch { }
        }
        #endif
        fputs(unavailable + "\n", stderr); exit(1)
    }
}
