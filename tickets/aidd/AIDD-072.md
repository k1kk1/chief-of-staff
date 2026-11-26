# AIDD-072：会話木に会話の要約を保存する

- Status：DONE
- Type：bugfix
- 重さ：normal
- Manager：Pi 親 Manager
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer
- 関連：会話木の詳細設計・`ct build`・`schedule run`
- 目的：会話木の要約が学習判定 JSON になる不具合を修正し本番の対象ノードを復旧
- 非対象：従量課金・会話木以外の本番データの消去・`.cos/` と `tickets/cos/` の変更
- 変更可：`src/ai_companion/` の修正に必要なファイル・対象テスト・承認された本番DBと定期実行設定・バックアップ
- 受け入れ条件：
  - 要約生成は要約文を返し学習判定 JSON を拒否することを Mock テストで確認し `./scripts/check.sh` が成功
  - DB全体をバックアップして会話木だけを作り直し level=0 summary の学習判定 JSON が0件・`ct_items` が351件以上であることをクエリで確認
  - 定期実行の会話木生成を再開し状態を確認
- 検証：対象テスト・`./scripts/check.sh`・本番DBの件数クエリ・定期実行の状態
- 承認：2026-11-27 オーナーが修正・事前バックアップ付きの本番対象ノード置換・定期実行の一時停止と再開・push を COS Orchestrator 経由で指示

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

2026-11-27 定期実行全体を一時停止（`schedule uninstall`） plist・launchd とも登録なし 停止前は 07:00・limit=10

再開：`PYTHONPATH=src python3 -m ai_companion schedule install --hour 7 --minute 0 --limit 10` 後に `schedule status` で登録を確認

原因：`ct build` が学習判定用の固定指示を使用 修正（ae1574e・bd8dd72） 版0.11.2（e6a336a） 対象23件・全733件成功（ResourceWarning あり） 修正差分の独立レビュー重大指摘0件

本番復旧：オーナーが会話木のみの再作成を承認 DB全体の控えは `/Users/kikki/.ai-companion/backups/companion-pre-ct-rebuild-20261126T152315Z.sqlite3`（0600・integrity_check ok）

控えのコピーで会話木の再作成と復元を予行後 本番の会話木のみ再作成（2026-11-27 00:38 JST・exit 0） ct_items=351・不変トリガー2件・非ct全表の内容一致・外部キー整合・view 351件の被覆を確認 要約待ち144件

旧indexの控え：`/Users/kikki/.ai-companion/conversation.pre-ct-rebuild-20261126T153909Z/index.md`

- 修正済み `ct build --limit 5`：exit 0・生成5・失敗0・使用2,898 tokens・要約待ち141件
- 再生成後：ct_items=351・level=0 summary の学習判定JSON 0件・不変トリガー2件・FK整合・integrity ok
- 非ct表は会話要約の audit_metrics 5件追加を除き控えと一致
- 定期実行を毎朝07:00・learn limit=10 で再登録 schedule status と `launchctl list` で登録確認 次回発火は未検証

## 延期した確認

モデル品質の評価は対象外 次回の定期実行は未検証

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | 指摘なし | 修正差分と Mock 受け入れ条件 | 対応不要 | BLOCKER・MAJOR 0件 | 0 |
| R2 | 指摘なし | 本番再作成スクリプトと承認範囲 | 対応不要 | BLOCKER・MAJOR 0件 | 0 |

## 質問

- 質問：事前バックアップ後に対象ノードと依存する上位ノードに限り不変トリガーを一時解除して再生成し 元のトリガーを復元する方針を承認するか
- 背景：詳細設計と既存コマンドには保存済みノードの置換手順がなく 追記専用のままでは対象ノードを修正できない 定期実行は停止中
- 提案：対象の特定・置換範囲・復旧手順を一時DBで検証し 独立レビューを経てから本番に適用する バックアップと復元手段の確認を先行する
- 回答：2026-11-27 オーナー決定 会話木の `ct_*` 表と `~/.ai-companion/conversation/` の view・index だけを捨て Hermes state.db から作り直す 会話木以外は維持 DB全体のバックアップを先に作成 不変トリガーを維持 既存の日次上限を守り未要約は許容

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-27 00:02 JST | 起票 → READY | Pi Manager | オーナーが修正と本番対象の復旧を指示 |
| 2026-11-27 00:02 JST | READY → IN_PROGRESS | Pi Manager | 定期実行の一時停止を委任 |
| 2026-11-27 | IN_PROGRESS → WAITING_DIRECTOR | Pi Manager | 追記専用ノードの置換手順は詳細設計にないため方針確認 |
| 2026-11-27 | WAITING_DIRECTOR → IN_PROGRESS | Pi Manager | オーナーが会話木だけの再作成を承認 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Pi Manager | 本番再作成・要約生成・定期実行再登録の検証結果を受領 |
| 2026-11-27 | IN_REVIEW → DONE | Pi Manager | 修正と再作成手順の独立レビュー重大指摘0件 受け入れ条件を確認 |
