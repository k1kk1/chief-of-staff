# Apple Foundation Models 有効化後の合成確認

- 実施日：2026-11-22
- 対象：有効化後の公開 API availability、固定合成入力による生成、合成知識デモの正規候補保存。
- 実行環境：macOS 27.2.1、Apple Swift 6.4.2、arm64。

## 結果

| 確認 | 結果 |
| --- | --- |
| `SystemLanguageModel.default.availability` を含む Probe | 成功。生成応答を取得 |
| 固定合成入力の生成と候補保存（`synthetic_knowledge_demo.py`） | 成功。デモは候補を正規安全性検証に通し、一時 DB に保存した |
| 対象ユニットテスト | 成功。10件 |
| モデル未準備 | 今回は該当せず |
| 実会話・実 DB | 使用せず、読み取り・モデル入力なし |

生成内容は記録していない。固定合成入力のみを使用し、PCC/server モデル選択、VM 作成、システム設定変更、ネットワーク状態変更、モデル追加取得、課金、外部データ送信、raspi 接続は行っていない。

## コマンド

- `swiftc -parse-as-library -o /tmp/apple-probe scripts/apple_local_model_probe.swift && /tmp/apple-probe` — 成功、生成応答を確認。
- `PYTHONPATH=src python3 scripts/synthetic_knowledge_demo.py` — 成功、合成候補の保存完了を確認。
- `PYTHONPATH=src python3 -m unittest tests.test_apple_local_model_probe tests.test_synthetic_knowledge_demo` — 10件成功。

単独の `swift scripts/apple_local_model_probe.swift` は `@main` とトップレベルコードのコンパイル条件により失敗した。`swiftc -parse-as-library` でビルドして実行する正しい形では成功した。

## 未検証・制約

- OS サービスを含むネットワーク通信の有無・隔離は未検証。生成成功は通信がなかったことの証明ではない。
- 仮想環境の準備可否に関する回答は未取得。VM 等の準備・設定変更には進んでいない。
- 実会話の知識化・効果、他の OS/API 状態は未検証。
