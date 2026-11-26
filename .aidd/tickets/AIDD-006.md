# AIDD-006：P1 雛形（init・ストア・アダプタ・取込・status）

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Claude Code（Opus 5.5）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：`docs/ai-companion-detailed-design-v1.0.md` §4〜§8.1・§11〜§14（秘匿化 §8.1 と replay §7.4 は P1 の範囲 補足規則は §7.5） 依存：AIDD-004・AIDD-005
- 目的 / 現状と期待する動作：詳細設計 §14 の順で 2種類のログを取り込み status で件数が見える CLI を作る
- 引き継ぎ（AIDD-005 より）：許可リスト（キー名・列挙値・組込みツール名・親キー）を P1 の資材として `tests/fixtures/` 生成器と共に保全（R2-02）/ 検証器は生成プレースホルダ族を除外し `file://` 検査を PATH 系キーに限る（R2-04）
- 非対象：圧縮・レビュー・知識管理・配布（P2 以降）
- 変更可のファイル / 変更禁止のファイル：変更可：`pyproject.toml` `scripts/check.sh` `scripts/fixtures/`（変換器と検証器） `src/ai_companion/` `tests/` / 変更禁止：`docs/`
- 受け入れ条件：
  - AT-01〜05 の P1 部分が通る
  - AT-12 の取込部分（無変更で LLM 呼出なし）が通る
  - `./scripts/check.sh` が成功
- 分割しない理由（受け入れ条件が3つを超える場合だけ）：なし
- 検証コマンド / 想定する結果 / 証拠の保存先：`./scripts/check.sh` / 終了コード 0 / 返却に結果を記載
- ユーザー承認が必要な判断 / 既存の承認：なし / 2026-11-19 修正プランの着手を承認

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

- 実装：`pyproject.toml` `scripts/check.sh` `scripts/fixtures/`（許可リスト・変換器・検証器） `src/ai_companion/`（init・discover・ingest・replay・status・run・hint 秘匿化 Codex/Claude Code アダプタ） `tests/`（18 モジュール 合成 fixture のみ）
- 統合確認：`./scripts/check.sh` 終了コード 0 392 件成功（Manager が再実行）
- 動作確認：一時の `AI_COMPANION_HOME` で `init`・`status` が終了コード 0
- バージョン：`__version__ = "0.1.0"`
- 受け入れ条件：AT-01〜05 の P1 部分・AT-12 の取込部分・check.sh 成功を満たす（レビューで試験の実効性を確認）

## 延期した確認

- Python 3.11〜3.14 での実行（構文のみ確認）・`pip install`・herdr 実機・Pi・launchd/cron での起動
- MINOR m-1〜m-9 は AIDD-007 へ

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| M-1 | MAJOR | auth_header の正規表現が二次時間（20,000 文字で 1.5 秒） | 所有量指定で線形化 試験追加 | 解消（16 万文字で 0.002 秒） | 1 |
| M-2 | MAJOR | JSON エスケープ直後の秘密が平文で残る | 左境界にエスケープを追加 REDACTION_VERSION=2 | 解消 | 1 |
| m-1〜m-9 | MINOR | 単独 ingest の許可確認・毒入り行・projects_hash・ラッパー判定・hint の保存・init の既定・head_hash の読み直し・試験の隙間・project 改名 | AIDD-007 へ（オーナー指示でトークン節約） | - | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-19 | 起票 → BACKLOG | Manager | オーナーが修正プランの着手を指示 |
| 2026-11-19 | BACKLOG → READY → IN_PROGRESS | aidd_dev_mid | AIDD-005 完了 詳細設計 v1.1 は再レビュー中のため差分で追従 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW | Manager | 実装の返却を受領 check.sh 終了コード 0（380 件）を Manager が再実行で確認 |
| 2026-11-19 | IN_REVIEW → IN_PROGRESS | aidd_dev_mid | MAJOR 2 件の修正 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 再レビュー BLOCKER・MAJOR 0 件 check.sh 392 件成功 |

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：満たす / check.sh 392 件・CLI の起動 / 0件 / aidd_reviewer（2回） / 上記 / 詳細設計 v1.1 と整合（orphan_exec の記述を同期） / MINOR 9 件が AIDD-007 に残る
