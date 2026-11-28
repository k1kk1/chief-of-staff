# AIDD-103：部分統合後も共有知識の更新を続ける

- Status：DONE
- Type：bugfix / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 依存：AIDD-083
- 目的：projectの一部統合で根拠digestが移動しても、共有scopeの知識を更新するproposalの整合性が壊れないようにする。
- 非対象：実DB・実ログ・実モデル、新たな安全境界や既存の共有適格性検査の拡張。
- 変更可：`src/cos_memory/project_merge.py`、`tests/memory/test_project_merge.py`。台帳・チケットはManagerのみ。範囲外の変更が必要ならManagerに報告する。
- 受け入れ条件：
  1. 合成DBで2 sessionの一部のみ統合し、共有scope targetの更新proposalが移動digestとの不整合で誤ってrejectedにならない。
  2. 既存の適格性検査を維持し、条件を満たすproposalはtargetと根拠の対応を保って公開できる。
  3. 未移動のdigest・proposal・知識は旧scopeに残ることを対象テストで確認し、独立レビュー・全件確認・コミットする。
- 検証：対象 unittest、バッチ後段 `./check.sh`。
- 承認：2026-11-28 ユーザーが残課題対応を指示。本番変更は含まない。

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

移動digestに結び付く共有scope targetのproposalをglobalに保ち、既存の共有適格性判定を通した公開を合成DBで確認。対象5件成功（担当報告）。独立レビュー重大指摘0件、全990件成功。

## 延期した確認

実DB・実ログによる検証は行わない。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | BACKLOG → READY → IN_PROGRESS | Manager | ユーザー指示、既存コードに基づき委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象5件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件・全990件成功 |

## 完了判定

未完了。
