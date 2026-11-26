# AIDD-073：短い会話を重複する中間層なしで開く

- Status：IN_REVIEW
- Type：bugfix
- 重さ：normal
- Manager：Pi
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別セッション）
- 関連する仕様：`docs/memory/conversation-tree-detailed-design.md` §143〜151、展開・検索・view
- 目的：内容が子の連結にすぎない中間層を表示せず、異なる内容の要約か葉を開く
- 方式：読み出し時に concat を透過する。既存55件を追記専用のまま扱え、§143〜151 の生成と512バイト超の要約・モデル呼び出しを変更しないため
- 非対象：DBの更新・削除、モデル呼び出し追加、`.cos/` と `tickets/cos/`
- 変更可：`src/cos_memory/conversation/`、関連する `tests/memory/test_ct_*.py`、必要なら `src/cos_memory/__init__.py`。台帳・チケットは Manager のみ
- 受け入れ条件：
  1. Mock テストで ct expand・view・search が concat を段として表示せず要約か葉まで開く
  2. 本番DBで `cos-memory ct expand --id 20 --size 4` を実行し同じ文が2段以上続かない出力を記録
  3. `./scripts/check.sh` 成功、コミット・push 済み、git status クリーン（存在しない場合は実際のハーネスを確認し差異を報告）
- 承認：2026-11-27 オーナーが着手・本番読み出し・push を指示

## 段階

- [x] 再現・原因特定
- [x] 修正
- [x] 回帰テスト
- [ ] レビュー
- [x] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

対象 unittest 25件成功。版 0.13.0。`scripts/check.sh` は存在せず `./check.sh` が738件成功。本番の未要約親直下に concat が表示される不備を修正中。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | view の concat 透過後の出力サイズで縮約しない | 透過後のサイズで縮約、候補枯渇時は設計どおり警告 | 再レビュー待ち | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-27 | READY → IN_PROGRESS | Manager | オーナー依頼で着手 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | 対象25件成功、独立レビューへ |
| 2026-11-27 | IN_REVIEW → IN_PROGRESS | Manager | R1 の修正を依頼 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | R1 修正と対象17件成功 |
| 2026-11-27 | IN_REVIEW → IN_PROGRESS | Manager | 本番確認で未要約親直下の concat 表示を検出 |
| 2026-11-27 | IN_PROGRESS → IN_REVIEW | Manager | 子 concat の修正と対象テスト成功 |

## 完了判定

未完了
