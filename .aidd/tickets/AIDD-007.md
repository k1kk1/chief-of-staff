# AIDD-007：P1 の堅牢化（AIDD-006 レビューの MINOR）

- Status：DONE
- Type：bugfix
- 重さ：normal
- Manager：Claude Code（Opus 5.5）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：`docs/ai-companion-detailed-design-v1.0.md` §7・§7.5 / AIDD-006
- 目的 / 現状と期待する動作：AIDD-006 のレビューで MINOR とした9件を直す（m-1 単独 ingest が設定から外した project を取り込み続ける / m-2 paths の絞り込みと project 改名 / m-3 毒入りの1件で discover・ingest が止まる / m-4 走査失敗時も projects_hash を更新 / m-5 `<タグ>` 始まりの発話を一律ラッパー扱い / m-6 hint の detail・format_version・native_session_id を無検証で保存 / m-7 init の雛形が既定で project を許可 / m-8 head_hash を窓と別に読み直す / m-9 試験の隙間）
- 非対象：P2 以降の機能
- 変更可のファイル / 変更禁止のファイル：`src/ai_companion/` `tests/` / `docs/`
- 受け入れ条件：
  - m-1・m-3・m-4・m-6・m-7 の再現例が試験で失敗しなくなる
  - `./scripts/check.sh` が成功
- 分割しない理由（受け入れ条件が3つを超える場合だけ）：なし
- 検証コマンド / 想定する結果 / 証拠の保存先：`./scripts/check.sh` / 終了コード 0 / チケットに記録
- ユーザー承認が必要な判断 / 既存の承認：m-2 は Manager 判断（2026-11-19）：discover のたびに sessions.cwd を現設定で再解決 許可外になれば隔離 同じ cwd を許可する別 id へは付け替え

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

- m-1〜m-8 を修正 回帰テスト 17 本（`tests/test_hardening.py` ほか） m-9（試験の隙間）は各修正の回帰テストで充足
- 統合確認：`./scripts/check.sh` 409 件成功（Manager が実行）
- バージョン：`0.1.1`
- m-7 の副作用：`init` 直後は許可 project が空のため `status` も終了コード 2（レビューで許容と判定）

## 延期した確認

- 手順書に「init → config.toml を編集 → discover」を明記 `status` を許可 project が空でも動かす案（P2 着手時に判断）
- MINOR 4 件（head_hash の内容差し替え検知・1行複数イベントの途中例外・except Exception の範囲・単独 ingest は次の discover まで paths の絞り込みを反映しない）は記録のみ

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R7-1〜4 | MINOR | 上記の延期した確認のとおり | 記録のみ | - | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-19 | 起票 → BACKLOG | Manager | AIDD-006 のレビューの MINOR をオーナー指示で後回し |
| 2026-11-19 | BACKLOG → READY → IN_PROGRESS | aidd_dev_mid | オーナーの目標「チケットを全て完了する」 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW → DONE | Manager | レビュー BLOCKER・MAJOR 0 件 check.sh 409 件成功 |

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：満たす / check.sh 409 件 / 0件 / aidd_reviewer / 上記 / 文書の変更なし / init 直後に status が使えない
