# AIDD-048：`learn` の実行役とモデルを選び 知識に記録する

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：AIDD-042・045・046 schema 8
- 目的：Pi・Codex・Claude・Hermes・Apple FM から実行役を選び 実行役・モデル名・エフォートを知識の版ごとに残す
- 現状：Pi だけ 知識の由来は手動 / 自動と作成者だけ Sonnet 5.5 の実験は5件すべて検証を通過（1件4.1〜5.1秒）
- 非対象：安全境界・モデル品質・知識の質の評価・実行役の自動切替・自動起動・API キー
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/`（`adapters/`・`compress/`・`normalize/` を除く）・`README.md`・関連テスト / 変更禁止 その他
- 受け入れ条件：
  - `learn --provider pi|codex|claude|hermes|apple-fm --model <モデル> --effort <段階>` で実行役を選べる（省略時は設定の値 `init` の既定は Pi の `openai/gpt-6-luna`） どの実行役も製品の必須依存にしない
  - 知識の版ごとに実行役・モデル名・エフォートを保存し `knowledge list` に表示 `knowledge add --provider --model --effort` でも記録できる（schema 8 既存の版は空）
  - 実行役ごとの失敗・応答なし・利用上限を種別で表示し 利用上限では job を消費せず止まる
- 検証：対象の単体テスト（受け入れ条件ごとに1〜3件）と移行 偽の各 CLI を使う Mock
- 承認：2026-11-24 オーナー「そうしましょう Codex, Claude, Pi, Hermes あとモデル名も」「エフォートも追加で」「Apple FMも追加して あとデフォルト設定をPi lunaにしておいて」

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（0.6.0）
- [x] 統合確認
- [x] 届ける
- [x] 動作確認（偽の CLI と実 DB の一時コピーでの移行）

## 作業・検証の結果

- 実装：pi・codex・claude・apple-fm と エフォートの選択・記録（schema 8） 既定は Pi の `openai/gpt-6-luna`
- Hermes：`--help` でツールを止める方法を確認できず実行役として未対応（由来の記録は可能） 製品コードに名前を置かない約束も維持
- テスト：全件 615件中2件失敗 → 修正 → 616件成功
- レビュー：1周目・2周目とも BLOCKER 0件・MAJOR 0件 tests/memory/test_learn_providers.py と README は2周目で未読
- 未検証：実際の codex・claude・apple-fm の呼出（claude の引数は実験の5件で動作）
- 既知の問題：apple-fm は出力512トークンまで Codex の機能名が変わると `--disable` がエラーになり得る
- 注意：要件の「Hermes Agent は実行時に依存しない」は維持（任意の実行役として CLI を呼ぶだけ Hermes なしでも動く） Hermes の課金の形は未確認

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | 全件615件中2件失敗（`src/` の hermes の文字列・`run` が review を import） | 文字列を除き 表を review の外へ移す | 解消（616件成功） | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 起票 → READY → IN_PROGRESS | Manager | オーナー承認 aidd_dev_mid へ委任 |
| 2026-11-24 | IN_PROGRESS 継続 | Manager | セッション終了で担当が中断 途中の差分（対象157件成功）を新しい aidd_dev_mid へ引き継ぎ 範囲を追加 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却 hermes は未対応の設定エラー |
| 2026-11-24 | IN_REVIEW → IN_PROGRESS | Manager | レビュー BLOCKER・MAJOR 0件 全件で2件失敗 修正1周目 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 再レビュー重大指摘0件 全件616件成功 |

## 完了判定

Hermes を除き受け入れ条件を Mock・レビューで確認 Hermes は未対応としてオーナーへ報告
