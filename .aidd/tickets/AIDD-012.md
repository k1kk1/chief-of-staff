# AIDD-012：ラベル付き評価コーパスを固定

- Status：DONE
- Type：chore
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：Manager が割当
- 関連する仕様 / 依存するチケット：要件 §7.1・§10、詳細設計 §8.2〜8.4/§13.1〜13.2、設計根拠 DR-09〜11。P2 の固定コーパス
- 目的 / 現状と期待する動作：P2 のマスキング・テンプレート化・Triage を同一データで比較できる、匿名化済み入力と期待ラベルを固定する。実ログは既存の匿名化 fixture 手順を使い、ラベル作成元と各例の根拠を記録する。
- 非対象：実ログの無断収集・コミット、未匿名化ログの保存、基準値/合格閾値の独自決定、LLM 評価やベンチマーク実装。
- 変更可のファイル / 変更禁止のファイル：変更可 `tests/memory/fixtures/`・`tests/memory/fixture_tools/` の追加/更新と本チケット。既存 fixture は必要性を記録してから変更。上位仕様は変更しない。
- 受け入れ条件：
  - コーパスが秘匿情報を含まず、既存 fixture 検証器で検査可能である。
  - 正解ラベルが出典範囲と判断根拠を持ち、少なくとも「単発訂正」「反復する無害出力」「類似する別エラー」「最終的に成功した回避策」を区別できる。
  - 無圧縮・マスキングのみ・マスキング＋テンプレート化＋Triage の比較で、重要情報再現、誤スキップ/誤集約、再取得、トークン量を測る対象が定義される。数値の合格閾値は勝手に設けない。
- 検証コマンド / 想定する結果 / 証拠の保存先：匿名化した実ログが含まれる対ごとに `python3 tests/memory/fixture_tools/validate.py <original.jsonl> <anonymized.jsonl> --hand-written` を実行（手書き本文がなければ `--hand-written` を外す）。秘匿・形式検査が成功し、対の対応と結果を本チケットに記録。合成 fixture は `PYTHONPATH=src python3 -m unittest tests.memory.test_fixture_tools` で生成物一致を確認。
- ユーザー承認が必要な判断 / 既存の承認：プライベート実ログの新規採取・コミットや目標値の変更は本チケットでは承認されていない。必要なら WAITING_DIRECTOR で判断を求める。匿名化済み既存 fixture と合成例を基本にする。

## 段階

- [x] 計画
- [x] 実施
- [x] レビュー
- [x] 統合確認

## 作業・検証の結果

`tests/memory/fixture_tools/eval_corpus.json` に合成 fixture 4例の出典行・正解ラベル・根拠と A/B/C 比較条件、重要事実再現・誤スキップ・誤集約・再取得・総トークンの測定方法を記録した。既存 fixture では単発訂正と失敗後の成功回避策を使い、生成器に反復成功出力・異なるエラーコード・雑談の合成例を追加した。実ログは使用していないため、匿名化済み実ログの対検証は対象なし。数値の合格閾値は設定していない。

対象確認：`PYTHONPATH=src python3 -m unittest tests.memory.test_fixture_tools` — 51 tests OK。`python3 -m json.tool tests/memory/fixture_tools/eval_corpus.json` — JSON 構文 OK。初回の fixture 名規則不一致を修正後に再実行し合格。

状態遷移：2026-11-20 BACKLOG → IN_PROGRESS → IN_REVIEW（親 Manager 委任・実装返却）。

## 延期した確認

未着手

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| 初回レビュー | BLOCKER・MAJOR なし | コーパス定義・生成 fixture・対象テスト | 修正不要 | 独立レビュー合格 | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-20 | BACKLOG → IN_PROGRESS | 担当サブエージェント | 親 Manager 委任 |
| 2026-11-20 | IN_PROGRESS → IN_REVIEW | 担当サブエージェント | 対象テスト合格、実装返却 |
| 2026-11-20 | IN_REVIEW → DONE | Manager | 独立レビューで BLOCKER・MAJOR なし、統合確認 `./check.sh` 410件成功 |

## 完了判定

受け入れ条件：合成コーパスの4分類、根拠付きラベル、比較測定定義を収録。確認：`tests.memory.test_fixture_tools` 51件 OK、JSON 構文 OK、`./check.sh` 410件成功。独立レビューで BLOCKER・MAJOR なし。未実施：実ログの匿名化対検証、実データでの性能評価、数値閾値の決定。
