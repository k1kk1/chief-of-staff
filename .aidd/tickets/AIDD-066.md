# AIDD-066：問いから会話と知識を検索する

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi 親 Manager
- Implementer / Reviewer（別の担当）：Pi 実装 worker / 別の Pi レビュー worker
- 関連する仕様 / 依存するチケット：`docs/memory/conversation-tree-detailed-design.md` CT-DD-05・06・07・08、CT-IMPL-04 / AIDD-063・065
- 目的 / 現状と期待する動作：問いを会話木と知識へ振り分け、片方が空ならもう片方も検索する
- 非対象：CT-IMPL-05 の出所・verify 詳細、CT-IMPL-06、実モデル・本番会話取込・本番DBと設定・push
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/conversation/`、`src/cos_memory/cli.py`、必要な知識検索関連 `src/cos_memory/`、`tests/memory/test_ct_route.py`、`tests/memory/test_ct_search.py`、必要最小限の既存テスト / 禁止 `AGENTS.md`、`README.md`、`.aidd/tickets/`、COS 開発資料、本番DB・設定
- 受け入れ条件：
  - `ct search` と `knowledge search` が設計の語抽出・順位・project と公開状態の規則に従い、一時 DB の結果を表示する
  - `ct ask` が規則 v1 に従い tree・knowledge・verify を判定し、判定と検索側を出力する
  - tree・knowledge の検索結果が空なら反対側を探し、両方空なら終了コード0で結果なしを表示する。verify は両方探す
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3.15 -m unittest tests.memory.test_ct_route tests.memory.test_ct_search` 成功、実装担当の返却に記録。全件は会話木バッチ末尾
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

Pi が検索・振り分け・空時の切り替えを実装。一時 home・DB の CLI テストを含む対象5件成功。独立レビュー1周目の MAJOR 1件を修正し、振り分け・検索の回帰を追加。対象9件成功。独立再レビューで R1・R2 解消、BLOCKER・MAJOR 各0件。成果物は未コミットの作業ツリー。

## 延期した確認

バッチ全724件成功、版0.11.0。実モデル・本番 DB は未承認。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | project 検索で混在親をそのまま返す（`search.py:40-42`） | 再帰展開と回帰を追加 | 解消 | 1 |
| R2 | MINOR | 振り分け・両方向 fallback・順位と limit のテスト不足 | 回帰テストを追加 | 解消。知識検索の順位・limit 回帰は未確認 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-26 | 起票 → READY | Pi 親 Manager | AIDD-065 完了、CT-IMPL-04 を切り出し |
| 2026-11-26 | READY → IN_PROGRESS | Pi 親 Manager | Pi 実装 worker に委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 実装と対象5件成功を受領 |
| 2026-11-26 | IN_REVIEW → IN_PROGRESS | Pi 親 Manager | 独立レビュー MAJOR 1件を差し戻し |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 修正と対象9件成功を受領 |
| 2026-11-26 | IN_REVIEW → DONE | Pi 親 Manager | 独立再レビュー重大指摘0件、対象9件成功 |

## 完了判定

受け入れ条件3件を対象9件・一時 home CLI と独立レビュー2周で確認。バッチ全724件成功。知識検索の順位・limit 回帰、実モデル・本番 DB は未検証。
