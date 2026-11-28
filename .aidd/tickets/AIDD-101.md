# AIDD-101：同期時に別の会話木も更新する

- Status：DONE
- Type：feature / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-097
- 目的：既定 `ct sync` が登録済みの全会話の build・view・index を更新する。既存 main の互換性を維持する。
- 非対象：PiやHermesの新しい自動発見、実ログ・本番DB・実モデルへのアクセス。
- 変更可：`src/cos_memory/cli.py`、`src/cos_memory/conversation/build.py`、`tests/memory/test_ct_e2e.py`、`tests/memory/test_ct_tree.py`、`docs/memory/conversation-tree-detailed-design.md`。台帳・チケットはManagerのみ。
- 受け入れ条件：
  1. 合成CLIで既定 sync は ingest 1回の後、main と登録済みの別会話を対象に build/view/index し、main の既存出力先と明示 `--conversation` の挙動を維持する。
  2. `--limit` は sync 全体のモデル呼出数上限。日次budget・usage-limitでも全会話の view/index を更新し、従来の終了コードとエラー中断を守る。
  3. 複数会話の出力分離を合成テストで確認し、独立レビュー・全件確認・コミットを行う。
- 検証：対象 unittest、バッチ後段 `./check.sh`。
- 承認：2026-11-28 ユーザーが残課題対応を指示。本番DBや定期実行設定の変更は含まない。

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

既定 sync は ingest 後の登録会話を main 優先・ID順に更新、明示指定は1会話のみ。合成CLI対象5件、修正後対象16件成功（担当報告）。独立再レビュー重大指摘0件、全987件成功。

## 延期した確認

本番への適用・実モデル・実ログの確認は行わない。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示・計画後委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象5件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 失敗した provider 呼出が上限から漏れる指摘を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象16件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 再レビュー重大指摘0件・全987件成功 |

## 完了判定

未完了。
