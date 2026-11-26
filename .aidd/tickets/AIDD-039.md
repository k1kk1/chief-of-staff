# AIDD-039：project 知識の版付き projection

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi Manager
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer
- 関連仕様：詳細設計 §9、`src/cos_memory/distribute.py`
- 目的：合成公開 project 知識を明示指定の管理領域に版付きで書き出し、別プロセスから current を参照する。
- 非対象：実データ、VM、外部送信、課金、global 配布、setup・リンク設置、DB schema 変更。
- 変更可：新規 `src/cos_memory/project_projection.py`、新規 `tests/memory/test_project_projection.py`、必要な場合のみ `src/cos_memory/distribute.py`。他ファイルは変更禁止。台帳と本チケットは Manager 担当。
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
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

- 実装：`7901eec`、`71585c6`、`5f999d6`、`715d9c9`。
- 合成データの対象試験：`PYTHONPATH=src:tests/memory python3 -m unittest tests.memory.test_project_projection` は6件成功。別プロセス読込、他 project・global 除外、失効後の再生成、切替失敗時の旧 current 保持を確認。
- 根拠出力：`cfa21a2`、`f9b188c`。`evidence.json` に知識版・同一 project の digest ID・検証済み evidence_refs を記録し、manifest の対象に含める。
- Python 3.15 の対象試験：`PYTHONPATH=src:tests/memory python3.15 -m unittest tests.memory.test_distribute tests.memory.test_project_projection` は11件成功。合成ログの正規経路から生成した知識と根拠の別プロセス読込、不正 JSON 時の旧 current 保持を確認。
- 独立再レビュー：BLOCKER 0件、MAJOR 0件。
- 整合性修正：`b7b1877`。公開根拠の空 evidence_refs と memory・skill 間の同一 knowledge_id を拒否し、両失敗時の current 不変と legacy generate の既定動作を対象試験で確認。
- Python 3.15.2 の対象試験：`PYTHONPATH=src:tests/memory python3.15 -m unittest tests.memory.test_distribute tests.memory.test_project_projection` は13件成功。正規合成経路の別プロセス読込を含む。
- 独立レビュー（`a4efd0b..b7b1877`）：BLOCKER 0件、MAJOR 0件。
- 統合確認：Python 3.15.2 で compileall と unittest discover を1回実行し、659件成功、2件スキップ。`/tmp/aidd039-integration.pvyZpr`。未コミットの `tests/test_mac_real_triage_launcher.py` を含む dirty 作業ツリーでの結果であり、HEAD 単独は未検証。
- 台帳は所有者の未コミット変更を保護して未更新。台帳の AIDD-039 BLOCKED 表記は本チケットの DONE と不整合。
- 同一内容の再生成は既存版との衝突で失敗する。外部プロセスによるパス検査後の同時改変は防止・検証していない。

## 延期した確認

実環境 setup、実データ、実 VM、ホスト通信、性能・品質評価、および HEAD 単独の全件確認は未検証。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | current 先の symlink を許容 | `71585c6` で拒否 | 重大指摘0件 | 1 |
| R2 | MAJOR | 管理領域の祖先 symlink を未検査 | `715d9c9` で拒否 | 重大指摘0件 | 1 |
| R3 | MINOR | 同一内容の再生成が衝突 | 後回し | 未実施 | 0 |
| R4 | MAJOR | 根拠ファイルに知識版がない | `f9b188c` で追加 | 重大指摘0件 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 新規 → IN_PROGRESS | Manager | オーナー依頼を優先 |
| 2026-11-24 | IN_PROGRESS → IN_REVIEW | Manager | 実装と対象試験の返却 |
| 2026-11-24 | IN_REVIEW → BLOCKED | Manager | 根拠の書出しと参照が未達 |
| 2026-11-24 | BLOCKED → IN_PROGRESS → IN_REVIEW | Manager | 根拠出力・対象試験・独立再レビューを実施 |
| 2026-11-24 | IN_REVIEW → IN_PROGRESS → IN_REVIEW | Manager | 根拠整合性の追加修正と対象試験 |
| 2026-11-24 | IN_REVIEW → DONE | Manager | 独立レビュー重大指摘0件と作業ツリーでの統合確認成功 |

## 完了判定

受け入れ条件と追加の安全拒否は対象試験で達成。独立レビューは重大指摘0件。統合確認は dirty 作業ツリーで成功し、HEAD 単独は未検証。延期事項は上記に記録。台帳の不整合は所有者の差分を保護して残す。機能は同時改変のない専用管理領域に限定する。
