# AIDD-097：管理役のセッションごとに会話木を使う

- Status：DONE / Type：feature / 重さ：normal
- 目的：全体用とプロジェクト用の管理役会話を別の会話木・入口から利用する
- 依存：AIDD-093 完了後。起動側の `--project` は別作業 COS-006 が担当し、同時編集しない
- オーナー決定：タブ名 `COS Orchestrator | 全体` と `COS Orchestrator | <project slug>` で会話を分ける。旧エージェント名タブと既存 main の扱いは設計で決め理由を記録
- 範囲：conv_id 別取込・連番・葉・親・view・index と会話別入口。view・expand・search・ask・index で会話を選択し、既定は従来互換
- 制約：既存 ct_nodes は追記専用、本番 DB 変更前 backup、データ消去禁止、モデルを呼ばない ct ingest。hook・launchd 再登録禁止、従量課金禁止。push は承認済み
- 受け入れ条件：
  1. 異なる2タブが別 conv_id と入口に分かれ、既存 main・旧形式の扱いを Mock で確認。`./check.sh` 成功
  2. backup 後に本番 ct ingest を1回実行し、会話別件数と入口パスを記録
  3. 独立レビュー・コミット・push・git status クリーン
- 設計：既存 main・入口は追記専用で維持し、旧エージェント名・識別不能の旧タブも main。今後の全体用・project slug は安定した別 conv_id に分ける。既存 main の履歴を移送・複製しない理由は追記専用・既存入口互換・重複防止
- 所有範囲：`src/cos_memory/conversation/`、必要な `src/cos_memory/cli.py`、対象 tests/memory。`src/cos_orchestrator/` は COS-006 所有のため変更禁止
- 対象確認：新旧 conv_id の独立・再取込・旧 main 保持・CLI 各操作を対象 unittest で確認

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 延期した確認

自動振分けは Orca title が取得できる Claude registry 経路のみ。Hermes 等は main 既定または明示指定、source watermark 共有時の複数会話運用は未検証。既定 sync は main の build/view/index のみ更新し、別会話の要約・view は別途指定が必要。

## 作業・検証の結果

独立レビュー2周で重大指摘0件。通常 sync の追加修正後 `./check.sh` 全966件成功。backup `/Users/kikki/.cos-memory/backups/companion-20261128T122308Z.sqlite3` 後にモデルなし ingest 1回（新規177件・失敗なし）。本番件数 main 668・global 4、project の新規木は未確認。入口は `~/.cos-memory/conversation/index.md` と `~/.cos-memory/conversation/cos-orchestrator-global/index.md`。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナーが会話木のセッション別分離を承認 |
| 2026-11-28 | BACKLOG → READY | Manager | main 保存と独立木の方針・範囲を確定 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | 実装担当へ委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却・対象52件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 同一 transcript 重複取込の重大指摘を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 重複修正・対象18件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 既定 ct sync の自動振分け抑止を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | sync 修正・対象21件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | レビュー重大指摘0件・全966件・本番 ingest と入口確認 |
