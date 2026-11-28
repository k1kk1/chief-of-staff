# AIDD-097：管理役のセッションごとに会話木を使う

- Status：BACKLOG / Type：feature / 重さ：normal
- 目的：全体用とプロジェクト用の管理役会話を別の会話木・入口から利用する
- 依存：AIDD-093 完了後。起動側の `--project` は別作業 COS-006 が担当し、同時編集しない
- オーナー決定：タブ名 `COS Orchestrator | 全体` と `COS Orchestrator | <project slug>` で会話を分ける。旧エージェント名タブと既存 main の扱いは設計で決め理由を記録
- 範囲：conv_id 別取込・連番・葉・親・view・index と会話別入口。view・expand・search・ask・index で会話を選択し、既定は従来互換
- 制約：既存 ct_nodes は追記専用、本番 DB 変更前 backup、データ消去禁止、モデルを呼ばない ct ingest。hook・launchd 再登録禁止、従量課金禁止。push は承認済み
- 受け入れ条件：
  1. 異なる2タブが別 conv_id と入口に分かれ、既存 main・旧形式の扱いを Mock で確認。`./check.sh` 成功
  2. backup 後に本番 ct ingest を1回実行し、会話別件数と入口パスを記録
  3. 独立レビュー・コミット・push・git status クリーン
- 次：AIDD-093 後に既存設計と本番データを保護する移行方針・所有範囲・対象テストを確定し READY 化

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | 起票 → BACKLOG | Manager | オーナーが会話木のセッション別分離を承認 |
