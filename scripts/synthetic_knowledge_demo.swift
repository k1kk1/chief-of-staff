// Synthetic-only FoundationModels adapter. Never accepts input from arguments, stdin, or files.
import Foundation
#if canImport(FoundationModels)
import FoundationModels
#endif

@main struct SyntheticKnowledgeDemo {
    static func main() async {
        let prompt = "架空の会話: 架空のCLIツールで設定ファイルを変更した後、再起動が必要と判明した。次回のための非定型知識候補をJSONで1件。形式: {\"scope\":\"project\",\"candidate\":\"...\"}。固定文面を再現しないこと。"
        #if canImport(FoundationModels)
        if #available(macOS 26.0, *) {
            guard case .available = SystemLanguageModel.default.availability else { fputs("unavailable\n", stderr); exit(2) }
            do {
                let response = try await LanguageModelSession().respond(to: prompt)
                print(response.content)
            } catch { fputs("generation_failed\n", stderr); exit(2) }
        } else { fputs("unavailable\n", stderr); exit(2) }
        #else
        fputs("unavailable\n", stderr); exit(2)
        #endif
    }
}
