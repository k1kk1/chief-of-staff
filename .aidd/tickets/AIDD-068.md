# AIDD-068：会話後の同期で入口を更新する

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi 親 Manager
- Implementer / Reviewer（別の担当）：Pi 実装 worker / 別の Pi レビュー worker
- 関連する仕様 / 依存するチケット：`docs/memory/conversation-tree-detailed-design.md` CT-DD-02〜04・07・08、CT-IMPL-06 / AIDD-065・067
- 目的 / 現状と期待する動作：`ct sync` で取込から index 更新まで進め、`schedule run` は `learn` の後に同期する
- 非対象：実モデル初回呼出・本番会話取込・本番DBや設定変更・スケジュール登録・push
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/conversation/`、`src/cos_memory/cli.py`、必要な schedule 関連 `src/cos_memory/`、`tests/memory/test_ct_e2e.py`、必要最小限の既存テスト / 禁止 `AGENTS.md`、`README.md`、`.aidd/tickets/`、COS 開発資料、本番DB・設定
- 受け入れ条件：
  - `ct sync` は ingest → build → view refresh → index write の順に進め、結果・終了コードを仕様どおり扱う
  - `schedule run` は `learn` 後に会話同期を呼び、既存スケジュールの振る舞いを保つ
  - 固定 Hermes 風 DB・Mock 実行役・一時 home の自動 E2E で同期から view・expand・ask まで動作する
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3.15 -m unittest tests.memory.test_ct_e2e` 成功。関連 schedule の対象テストも実行し返却に記録。全件はバッチ末尾
- ユーザー承認が必要な判断 / 既存の承認：2026-11-26 オーナーが CT-IMPL-02〜06 の実装を指示。実モデル初回呼出・本番会話取込・本番設定変更・push・勝手なコミットは禁止

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

Pi が `ct sync` と schedule の learn 後接続を実装。Mock CLI E2E と schedule を含む対象17件成功。独立レビュー重大指摘0件。バッチ全件724件中2件失敗（verify の IndexError、origin の scripts 依存検査）を修正し、対象21件成功。統合修正の独立レビューも重大指摘0件。全件724件成功、版 0.11.0。成果物は未コミットの作業ツリー。

## 延期した確認

実モデル・本番会話・本番 DB・実スケジュールは未承認のため未検証。今回のオーナー指示でバッチ単位の区切りコミットを行う。push は未実施。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-26 | 起票 → READY | Pi 親 Manager | AIDD-067 完了、CT-IMPL-06 を切り出し |
| 2026-11-26 | READY → IN_PROGRESS | Pi 親 Manager | Pi 実装 worker に委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 実装と対象17件成功を受領 |
| 2026-11-26 | IN_REVIEW → IN_PROGRESS | Pi 親 Manager | 独立レビュー重大指摘0件。バッチ全件2件失敗の統合修正を委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 統合修正と対象21件成功を受領 |
| 2026-11-26 | IN_REVIEW → DONE | Pi 親 Manager | 統合修正レビュー重大指摘0件、全724件成功、版0.11.0 |

## 完了判定

受け入れ条件を対象17件と独立レビューで確認。統合修正を再レビューし、全724件成功。実モデル・本番 DB・実スケジュールは未検証。
