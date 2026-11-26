# AIDD-070：本番の会話木と知識学習を稼働する

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi 親 Manager
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer
- 関連：AIDD-063〜068 の本番手順と既存の自動 `learn` 設定
- 目的：本番DBで会話木の取込と学習を実行し定期学習を有効にする
- 非対象：データの消去や作り直し・従量課金・`.cos/AGENTS.md` と `.aidd/tickets/COS-*.md` の変更
- 変更可：本番DBとその設定・定期実行設定・事前バックアップ（必要な範囲のみ）
- 変更禁止：リポジトリ内の実装・他者の作業・上記非対象
- 受け入れ条件：
  - 本番DBの変更前にバックアップを作成し場所を記録
  - 本番で `ct build` と `learn` を実行し成功数と失敗数を記録
  - 朝7時の `learn` など既存の定期実行が本番設定で有効なことを確認
- 検証：`learn` の終了コード・各処理の件数・定期実行の設定と状態を記録 `ct sync` の終了コードは判定対象外
- 承認：2026-11-26 オーナーが本番稼働と main の push を COS Orchestrator 経由で承認
- 判定変更：2026-11-26 オーナー決定 A により `ct sync` の終了コードを条件から除外し記録済み件数で判定

## 段階

- [x] 計画
- [x] 実装
- [ ] テスト（対象外：コード変更なし）
- [x] レビュー
- [ ] バージョン更新（対象外：コード変更なし）
- [ ] 統合確認（対象外：直前の AIDD-069 で全730件成功）
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

本番DB変更前の控え：`/Users/kikki/.ai-companion/backups/companion-20261126T122014Z.sqlite3`（20,791,296 bytes）

- `learn --limit 10`：exit 0・処理10・公開4・学習なし6・失敗0・重複0・32,982 tokens
- `ct sync`：取込1,632・新規351・重複0・同一プロセス内の `ct build` は calls=5・built=5・failures=0・budget=false・usage_limit=false viewとindexまで到達
- `ct sync` のOS終了コードと `ct build` の内部戻り値は記録されておらず未確認 再実行なし
- 朝7時 `learn`：launchd 登録済み・limit 10 前回自動実行は 2026-11-26 07:01 JST exit 0 次回は未検証
- 本番設定と定期実行設定の変更なし 実モデルは Pi `openai/gpt-6-luna` medium

## 延期した確認

モデル品質の評価は対象外 次回の定期実行結果と `ct sync` のOS終了コードは未確認

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | `ct sync` 終了コードが未記録 | 実行担当の出力と未確認範囲を記録 | 2周目も証拠不足 オーナー決定で判定対象外 既知の問題として残す | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-26 | 起票 → READY | Pi Manager | オーナーの本番稼働の承認 |
| 2026-11-26 | READY → IN_PROGRESS | Pi Manager | 本番手順の確認を委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi Manager | 本番稼働と件数の返却を受領 |
| 2026-11-26 | IN_REVIEW → DONE | Pi Manager | オーナー決定 A 終了コードの条件を外し件数で判定 |
