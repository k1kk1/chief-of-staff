# AIDD-076：起動し直した管理役の会話を自動で取り込む

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別セッション）
- 関連仕様：会話木 CT-BD-02、AIDD-074 の明示 JSONL、既存 Claude SessionStart hook
- 目的：新しい Claude Code 管理役セッションも作業セッションを混ぜず会話木の1本の連番に取り込む
- 方式：SessionStart の入力と Orca セッションIDで対応を記録し、Orca の title が `COS Orchestrator |` 接頭辞のものだけを選び、認定済みの対応を保存する。Orca 利用不能時も認定済みだけを読み込む。既存の明示指定は別途維持し重複排除する。現セッションは既存の明示設定を利用する
- 非対象：会話本文に現れるIDによる識別、従量課金、ユーザーの未追跡 `untitled.md` の変更・削除
- 変更可：`src/cos_memory/`、関連する `tests/memory/`、必要な資料。台帳とチケットは Manager のみ
- 受け入れ条件：
  1. Mock で管理役2セッションを順に1本の連番に取り込み、Worker・Pi Manager は除外。`./check.sh` 成功
  2. 本番 `ct ingest` を1回実行し終了0、現在の管理役の最新発言が入ったことを件数・時刻で示す
  3. コミット・push と git status クリーン（既存の未追跡 `untitled.md` は保護し、残る場合は明記）
- 承認：2026-11-27 オーナーが着手・本番 ingest 1回・push を指示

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

対象29件・全747件成功、独立レビュー重大指摘0件。本番 `ct ingest` は終了0で8件追加、全470件。現管理役セッション119件、最新 `2026-11-27T02:06:48.211Z` は原ログ末尾の対象発言と一致。事前控え `~/.cos-memory/backups/companion-20261127T022113Z.sqlite3`。既存 `.claude/settings.local.json` に SessionStart hook が設定済み。着手時からの未追跡 `untitled.md` は保護する。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 質問

- 質問：着手時からある未追跡 `untitled.md` を保持したまま、クリーン条件の例外として完了してよいか。
- 回答：2026-11-27 オーナー承認。`untitled.md` はオーナーのファイルとして除外し、削除・移動・コミットしない。
- 背景：他の変更をコミットしても、このファイルが `git status` に残る。内容・所有者は未確認で、削除や移動はしていない。
- 提案：例外として保持し、成果物のみをコミット・push する。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-27 | READY → IN_PROGRESS | Manager | オーナー依頼で着手 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | 実装・対象29件成功 |
| 2026-11-27 | IN_REVIEW → WAITING_DIRECTOR | Manager | 既存の未追跡ファイルでクリーン条件を満たせない |
| 2026-11-27 | WAITING_DIRECTOR → DONE | Manager | オーナーが未追跡ファイルの例外を承認 |

## 完了判定

条件1・2を確認。条件3はオーナーの `untitled.md` を除外する例外を承認済み。実際の新規 Claude セッションのフック起動は未検証。
