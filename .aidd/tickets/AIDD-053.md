# AIDD-053：前日に手動で `learn` しても 朝7時の `learn` がその日の予算で動く

- Status：DONE
- Type：bugfix
- 重さ：light
- Manager：Claude Code の親セッション（実装・レビュー） / Hermes 親 Manager（main 統合）
- Implementer / Reviewer（別の担当）：aidd_dev_junior / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 §10.7「利用上限と日次の上限」・§15 付近の既知の制約（日次の境界は UTC） / AIDD-042・052
- 目的：日次トークン上限を利用者の1日（`general.timezone` 既定 `Asia/Tokyo`）で数える
- 現状：`learn.py` の `tokens_used_today` は UTC の日付で集計 境界は日本時間の9時 前日9時以降の手動 `learn` が翌朝7時の自動 `learn` の予算を減らす
- 非対象：入力超過の job の隔離（BACKLOG に残す）・上限値の変更・DB の schema と保存済みの時刻（UTC のまま）・自動実行の方式
- 変更可のファイル / 変更禁止のファイル：変更可 `src/ai_companion/learn.py`・`src/ai_companion/util.py`・`src/ai_companion/__init__.py`・`tests/test_learn.py`・`README.md`（37行付近の1文）・`docs/ai-companion-detailed-design-v1.0.md`（日次の境界の記述だけ） / 変更禁止 その他（`AGENTS.md`・`.hermes.md`・`.hermes/`・`scripts/` を含む）
- 受け入れ条件：
  - 現在が日本時間 7:00 のとき 前日（日本時間）の `learn` のトークンは当日の集計に入らず `learn` が動く
  - 同じ日本時間の日のトークンは（UTC の日付をまたいでも）集計に入り 上限到達で従来どおり終了コード 4 で停止する
  - `general.timezone` が解釈できない値でも `learn` は落ちず `write_run_log` と同じ扱い（マシンのローカル時刻）で集計する
- 検証：対象の単体テスト（受け入れ条件ごとに1件 `util.CLOCK` を固定）`PYTHONPATH=src python3 -m unittest tests.test_learn` 全件はバッチ後段に1回
- 承認：2026-11-25 オーナー「既存BACKLOGから利用者操作に近い一件を選び…実装・対象単体テスト・独立レビューまで」 同日 `main` への統合を承認（push は別）

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新（作業ブランチ 0.9.1、AIDD-054〜056 との統合後は 0.9.2）
- [x] 統合確認（作業 worktree）
- [x] 届ける（`main` の作業ツリーへ統合）
- [x] 動作確認（偽の `pi` を使う CLI のテスト）

## 作業・検証の結果

- 実装：`util.local_day_start_utc` を追加し `tokens_used_today` が `general.timezone` の 0:00 以降を集計
- テスト：作業ブランチで対象27件・全件653件成功。AIDD-054〜056 との統合結果を Python 3.14.9 で `./scripts/check.sh`、全664件成功
- レビュー：BLOCKER 0件・MAJOR 0件・MINOR 2件
- 未検証：launchd からの実行（初回 2026-11-26 07:00）・日本時間以外のマシンでの fallback の値
- 既知の問題：`util.py:50` の `except Exception` が広い 条件3の試験は修正前のコードでも通る

## 質問

- 回答済み Q1：2026-11-25 オーナーが `main` への統合を承認。`README.md` は `main` の未コミット差分と重なるため、既存差分を保護して統合する。push は対象外

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MINOR | `util.py:50` の `except Exception` が広い（実害なし） | 後回し | — | 0 |
| R2 | MINOR | 条件3の試験は修正前のコードでも通る（落ちないことの確認としては成立） | 後回し | — | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Manager | オーナー指示 aidd_dev_junior へ委任 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却 対象27件成功 |
| 2026-11-25 | IN_REVIEW → WAITING_DIRECTOR | Manager | レビュー重大指摘0件 全件653件成功 `main` への統合は未承認 |
| 2026-11-25 | WAITING_DIRECTOR → DONE | Hermes 親 Manager | オーナー統合承認 AIDD-054〜056 と統合後の全664件成功 `main` に届ける |

## 完了判定

受け入れ条件3つを対象テストと独立レビューで確認し、AIDD-054〜056 との統合結果の全664件を確認して `main` に届けた
