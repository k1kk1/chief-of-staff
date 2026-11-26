# AIDD-067：知識の出所と現在の状態をたどる

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi 親 Manager
- Implementer / Reviewer（別の担当）：Pi 実装 worker / 別の Pi レビュー worker
- 関連する仕様 / 依存するチケット：`docs/memory/conversation-tree-detailed-design.md` CT-DD-05・06・07・08、CT-IMPL-05 / AIDD-066
- 目的 / 現状と期待する動作：知識から会話の葉または原ログの出所へ戻り、現在の正しさの問いで知識の版・状態と作業状態を示す
- 非対象：CT-IMPL-06、実モデル・本番会話取込・本番DBと設定・push
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/conversation/`、`src/cos_memory/cli.py`、必要な既存知識・作業状態読取関連 `src/cos_memory/`、`tests/memory/test_ct_route.py`、`tests/memory/test_ct_origin.py`、必要最小限の既存テスト / 禁止 `AGENTS.md`、`README.md`、`.aidd/tickets/`、COS 開発資料、本番DB・設定
- 受け入れ条件：
  - `ct origin` は固定の knowledge 参照から葉と原ログへ到達でき、会話木にない知識の既存の出所記録を示す
  - `ct ask` の verify は指定 ID または検索上位の知識の ID・版・状態を出し、作業状態を確認できない場合はその旨を表示する
  - 一時 DB と Mock を使う `tests.memory.test_ct_route`・`tests.memory.test_ct_origin` が成功し、CLI 経路を検証する
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3.15 -m unittest tests.memory.test_ct_route tests.memory.test_ct_origin` 成功、実装担当の返却に記録。全件は会話木バッチ末尾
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

Pi が `ct origin` と verify の知識状態・作業状態未確認表示を実装。対象4件成功。独立レビュー1周目の MAJOR を修正し、Mock の読取成功・失敗を追加。対象5件成功。独立再レビューで R1 解消、BLOCKER・MAJOR 各0件。成果物は未コミットの作業ツリー。

## 延期した確認

バッチ全724件成功、版0.11.0。実モデル・本番 DB は未承認。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | verify が作業状態の読取を試さず常に未確認（`cli.py:551`） | Orca 読取と Git status、Mock 回帰を追加 | 解消 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-26 | 起票 → READY | Pi 親 Manager | AIDD-066 完了、CT-IMPL-05 を切り出し |
| 2026-11-26 | READY → IN_PROGRESS | Pi 親 Manager | Pi 実装 worker に委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 実装と対象4件成功を受領 |
| 2026-11-26 | IN_REVIEW → IN_PROGRESS | Pi 親 Manager | 独立レビュー MAJOR 1件を差し戻し |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 読取修正と対象5件成功を受領 |
| 2026-11-26 | IN_REVIEW → DONE | Pi 親 Manager | 独立再レビュー重大指摘0件、対象5件成功 |

## 完了判定

受け入れ条件を対象5件・Mock CLI と独立レビュー2周で確認。バッチ全724件成功。実ワークスペース・実データは未検証。
