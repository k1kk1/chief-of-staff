# AIDD-039：project 知識の版付き projection

- Status：BLOCKED
- Type：feature
- 重さ：normal
- Manager：Pi Manager
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer
- 関連仕様：詳細設計 §9、`src/ai_companion/distribute.py`
- 目的：合成公開 project 知識を明示指定の管理領域に版付きで書き出し、別プロセスから current を参照する。
- 非対象：実データ、VM、外部送信、課金、global 配布、setup・リンク設置、DB schema 変更。
- 変更可：新規 `src/ai_companion/project_projection.py`、新規 `tests/test_project_projection.py`、必要な場合のみ `src/ai_companion/distribute.py`。他ファイルは変更禁止。台帳と本チケットは Manager 担当。
- 受け入れ条件：
  1. 合成一時 DB と専用一時管理領域で生成し、別プロセスが current/CONTEXT.md と根拠を参照できる。
  2. 対象 project の公開中かつ失効していない知識だけを使い、失効・除外後の再生成で current から消える。他 project・global は含まれない。
  3. path traversal、symlink、既存ファイル上書きを防ぎ、原子的切替の失敗時は旧 current を保持する。
- 検証：対象 unittest と合成一時ディレクトリでの機能確認のみ。外部通信・実データ禁止。
- 承認：今回の依頼で上記の範囲を承認済み。

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：限定機能の追加、広い版管理は非対象）
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

- 実装：`7901eec`、`71585c6`、`5f999d6`、`715d9c9`。
- 合成データの対象試験：`PYTHONPATH=src:tests python3 -m unittest tests.test_project_projection` は6件成功。別プロセス読込、他 project・global 除外、失効後の再生成、切替失敗時の旧 current 保持を確認。
- 生成物には知識の根拠が含まれない。別プロセスからの根拠参照は未達。
- 同一内容の再生成は既存版との衝突で失敗する。外部プロセスによるパス検査後の同時改変は防止・検証していない。

## 延期した確認

実データ、実 VM、外部通信、性能・品質評価は対象外。ユーザー指定の少数の機能確認に限定したため全件統合確認は未実施。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | current 先の symlink を許容 | `71585c6` で拒否 | 重大指摘0件 | 1 |
| R2 | MAJOR | 管理領域の祖先 symlink を未検査 | `715d9c9` で拒否 | 重大指摘0件 | 1 |
| R3 | MINOR | 同一内容の再生成が衝突 | 後回し | 未実施 | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 新規 → IN_PROGRESS | Manager | オーナー依頼を優先 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Manager | 実装と対象試験の返却 |
| 2026-11-24 | IN_REVIEW → BLOCKED | Manager | 根拠の書出しと参照が未達 |

## 完了判定

未達。根拠参照を実装・検証するまで DONE にしない。現状の機能は同時改変のない専用管理領域に限定する。
