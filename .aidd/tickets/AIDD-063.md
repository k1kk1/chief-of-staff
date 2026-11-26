# AIDD-063：`ct ingest` で管理役の会話を取り込み `ct expand` で葉から元の発言まで読める

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Claude Code の親セッション
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：会話木の詳細設計 CT-DD-01・02・03（モデルを使わない部分）・05（展開）・07（CT-IMPL-01） / AIDD-060〜062
- 目的 / 現状と期待する動作：管理役の会話を辿る操作がない → 取り込んだ会話を連番と葉にし 葉から元の発言まで読める
- 非対象：モデルでの要約と `ct build`（CT-IMPL-02）・view と `index.md`（03）・検索と振り分け（04）・`ct origin`（05）・`ct sync` と schedule（06）・`ct source adopt`・`--project` の省略（03）
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/conversation/`（新規）・`store/migrate.py`・`cli.py`・`config.py`・`__init__.py`（版 0.10.0）・`tests/memory/test_ct_*.py`（新規）・`tests/` の schema 版を固定した既存テスト・会話木の詳細設計 / 変更禁止 `README.md`・`AGENTS.md`・その他
- 作業場所：worktree `~/orca/workspaces/chief-of-staff/aidd-063`（`k1kk1/aidd-063`）`main` は朝7時の `learn` とフックが直接使うため 本番適用の承認まで統合しない
- 受け入れ条件：
  - `ct ingest` を2回実行しても項目が増えず 連番が 0 から欠番なし（重複・圧縮の要約・対象外のセッションを除く）
  - `ct expand --id N --size 1` が葉の1行と元の発言を表示し 元の発言がないときは「元の発言なし」を表示する（Hermes の DB は書き換わらない）
  - schema 8 の DB にどのコマンドが最初に触れても 移行前の控えが1つできる 控えが作れなければ移行しない
- 検証コマンド：`PYTHONPATH=src python3 -m unittest tests.memory.test_ct_store tests.memory.test_ct_ingest tests.memory.test_ct_expand` バッチ後段に `./check.sh`
- 承認：2026-11-25 オーナー「はい 進めて」 2026-11-26 オーナーが `main` 統合・本番 DB schema 9 移行・`hermes_db` 追加を明示承認 push は未承認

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

- 着手前の確認（読み取り専用）：本文が異なる4組の元の発言はすべて最初の行 最大バイト数の案は圧縮の要約を採るため訂正（詳細設計 v0.2）
- 実装：`93e4ba5`（0.10.0）・Manager の是正（守りのテスト・`orca agent launch`）対象27件・全694件成功（`./check.sh` worktree）
- 実データの試行（一時の COS DB Hermes の DB は読み取りだけ 試行後に削除）：274項目（user 116・assistant 115・委任 43）連番 0〜273 欠番なし 2回目と `--full` で追加0件 元の発言の再取得 274/274（0.59秒）要約待ち 99葉 136 KB・親 19件 試行の前後で Hermes の DB ファイルは同一
- 範囲外の変更：`tests/memory/test_harness.py` の Hermes 依存の検査が `conversation/` で外されていたため Manager が是正（語の使用だけ許し import とパスの参照は禁止のまま）`test_schedule` は控えのテストの順序だけ変更
- 既知の問題：返却（`return`）は実データで0件（管理役は `orca agent read` で返却を読む）要約の前の葉は「未要約」`hermes_sources` を後から増やしたら `ct ingest --full` が必要
- 本番適用の手順：統合の直後に移行する（schema 8 のままだと SessionStart フックが知識を渡さない `claude_hook.py:121`）朝7時の `learn` より前に実施
- 質問：下記

## 本番適用の結果

- 統合コミット `96419b6`（親 `9f74708`・`7111bf5`）を root `main` に早送り 対象27件・全694件成功 Python 3.15.2
- 本番 DB は schema 9・`integrity_check` ok 移行前控えは `~/.ai-companion/aidd063-preflight-03DYoo/companion-schema8.sqlite3`（schema 8・`integrity_check` ok）設定控えも同ディレクトリ
- `hermes_db` のみ追加 入力は default profile の `~/.hermes/state.db` owner・列・実ファイル同一性を確認 既存設定は維持
- hook・learn・schedule の分離テスト64件成功 本番取込・実モデル実行なし 朝の learn は終了コード0・停止中
- 本番移行の最初の呼出は `WriterLock` の import 誤りで DB を開く前に失敗 正しい import で直後に移行 root 既存26ファイルの内容と権限を保護 push なし
- 独立再レビューは指定 reviewer モデルの代わりに Pi terra medium を使用 BLOCKER・MAJOR 0件

## 延期した確認

本番の実データ取込・実モデル実行・移行後の実運用 hook／次回自動 learn は未実施

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MINOR | 要約待ちの葉を後で作るとき親の生成が必要 | CT-IMPL-02 へ引き継ぎ | - | 0 |
| R2 | MINOR | `hermes_sources` を増やすと古いセッションを読まない | 既知の問題 `--full` で回復 | - | 0 |
| R3 | MINOR | 先頭行が同じ別 DB への置換を検出できない | 既知の問題 | - | 0 |
| R4 | MINOR | 移行までフックが無言で知識を渡さない | 本番適用の手順に追加 | - | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → READY → IN_PROGRESS | Claude Code の親 Manager | オーナー「はい 進めて」 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW | Claude Code の親 Manager | 実装の返却を受領 |
| 2026-11-25 | IN_REVIEW → WAITING_DIRECTOR | Claude Code の親 Manager | 独立レビュー BLOCKER・MAJOR 0件 是正分は未レビュー 本番適用の回答待ち |
| 2026-11-26 | WAITING_DIRECTOR → DONE | Pi 親 Manager | オーナー明示承認 統合・本番移行・検証完了 |
