# Apple Foundation Models の利用可能性確認

確認日：2026-11-23

## 結果

- Mac：macOS 27.2.1、Apple M4 Pro、48 GB メモリ。Foundation Models SDK の実行環境は利用可能。
- 設定変更：なし。System Settings の画面確認は画面ロックのため未実施。モデル生成が成功したため、設定の有効化や画面操作は行わなかった。
- ダウンロード：今回、手動のダウンロードやインストールはしていない。既にモデル準備が完了していたか、前回以降に準備状態が変わったかは識別できない。
- SDK availability：今回の固定入力実行では生成成功。したがって実行時点の SystemLanguageModel はリクエスト可能だった。過去の `modelNotReady` が起きた具体的原因は、当時の状態を保存していないため特定できない。
- 合成生成：成功。出力は架空の会話に関する短文。実会話・DB・ユーザー入力は使っていない。

## 実行と根拠

- `xcrun swiftc -parse-as-library scripts/apple_local_model_probe.swift -o <一時実行ファイル>`：成功。
- 一時実行ファイルを起動：成功し、合成プロンプトへの日本語出力を得た。終了後、一時実行ファイルを削除。
- 初回の `xcrun swift scripts/apple_local_model_probe.swift` は `@main` とトップレベルコードの扱いにより失敗。Swift コンパイラを `swiftc -parse-as-library` で呼ぶことで回避した。ソース変更は不要。
- Apple 公開 API 文書は `SystemLanguageModel` を「on-device Apple Foundation Model」と説明し、availability をモデル利用可能状態の判定手段としている。SDK の availability が成功しても、OS サービスの通信経路・外部通信の有無をこの試験から証明するものではない。

## 公開情報

- [Apple Foundation Models](https://developer.apple.com/documentation/foundationmodels)
- [SystemLanguageModel](https://developer.apple.com/documentation/foundationmodels/systemlanguagemodel) — オンデバイスモデルの公開 API。
- [SystemLanguageModel.availability](https://developer.apple.com/documentation/foundationmodels/systemlanguagemodel/availability-swift.property) — モデルの利用可能性を返す API。Apple の公式 JSON 文書は「The availability of the language model」と説明し、`available` をリクエスト可能な状態としている。

## 制限・未検証

- 画面ロックで System Settings を確認できず、Apple Intelligence の設定状態やモデルのダウンロード状態は直接確認していない。
- 過去の `modelNotReady` を含む SDK エラー詳細は試作コードが意図的に隠すため、原因判別・再現はできていない。
- OS 側 Foundation Models サービスの通信有無、通信先、通信内容は未検証。実会話・秘密・実 DB での利用は行わず、別途安全境界の確認が必要。
- 無料モデルの個別ダウンロードは未実施。Apple 公開資料から今回の環境で利用者が行う手動準備手順を確定できず、推測による設定変更・ダウンロードは行っていない。
