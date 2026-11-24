# AIDD-034：global 適格性の構造化候補と来歴

- Status：取り下げ
- Type：research
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer：aidd_dev_mid（ctx_f2985059f4a0） / aidd_reviewer（ctx_fe088e8d92cf）
- 関連する仕様 / 依存するチケット：AIDD-030、要件 §4.4、詳細設計 §§9〜10
- 目的：global 適格性の positive 判定に使える、非機密・project 非依存の事実源と信頼境界を確認し、専用構造化 fact 型と来歴の検証可能な設計を整理する。
- 非対象：事実源や分類保証の架空設定、外部 LLM 送信、課金、本番変更、物理削除。
- 変更可：本チケットと調査結果の新規文書。実装は別途計画。
- 受け入れ条件：実在する事実源と信頼境界の根拠、偽陽性・秘匿・project 分離の検証案、AIDD-030 の実装可否を記録する。根拠不足なら隔離を維持する。
- 検証：関連仕様・候補スキーマとの整合確認、独立レビュー。
- 承認：オーナーは安全に検証できる狭い構造化候補の自動公開を承認。外部事実源は必須とせず、不確実なら隔離する。

## 段階

- [x] 調査
- [x] 報告
- [ ] 判断

## 作業・検証の結果

- 固定入力候補の比較：`docs/research/aidd-034-fixed-input-candidates.md`。評価 corpus、匿名化 fixture、合成 gate は具体的な検査命題を持つが、共有知識としての有用性、開示許諾・非 project 性・独立性を立証できない。
- 独立レビュー指摘0件。文書調査のため試験は未実施。実データの開示適格性・失効伝播・migration は未検証。global は隔離を継続。

- 完成に向けた実現可能性：`docs/research/aidd-034-completion-feasibility.md`。現行資産では実用的な非 project 入力・生成主体・開示値域が未確立。将来の設計条件・失効と migration の検証案を整理し、推測による接続を行わない。
- 独立レビュー指摘0件、対象試験10件、作業ツリーの統合確認528件成功。生産 positive・実データの開示適格性・失効伝播・migration・独立根拠は未検証。

- ローカル生成境界の調査：`docs/research/aidd-034-local-generator-boundary.md`。候補は呼出元由来の自由文で、作者性と開示可能値域を保証できない。fail-closed extractor は設計候補に留まり、失効伝播・migration も未成立。
- 対象試験10件、作業ツリーの統合確認516件成功。独立レビュー BLOCKER・MAJOR・MINOR 各0件。実データ・生産 positive・失効伝播・migration は未検証。global の隔離を継続。

**確認範囲では安全な global positive 判定の事実源を確認できず 隔離を維持**

- 調査範囲：リポジトリの仕様・実装・テスト・fixture とローカル実行環境の存在確認
- 調査方法：`rg` による global・provenance・evidence_refs の検索と関連箇所の照合
- 未確認：外部事実源の網羅的な存在調査と実ログの内容
- 環境：macOS Darwin 27.2 arm64 / Python 3.15.2
- 反証候補：`test -d` で `~/.codex/sessions`・`~/.claude/projects`・`~/.hermes` の存在を確認
- 実行ファイル：`command -v` で `herdr`・`claude`・`codex` の存在を確認
- 限界：これらを独立した非機密の共有適格性の事実源や不変来歴としては確認できない 内容は未読
- 要件：`docs/ai-companion-requirements-v1.3.md:114,159-163` の FR-09 は元ログ範囲への追跡を要求し FR-20 は出所・根拠・機密・project 固有情報・共有適格性の自動検査と不確実時の隔離を要求
- 候補と信頼境界：`src/ai_companion/store/knowledge.py:50-56,75-84,104` は候補が指定する digest と scope を照合するが 一般化可能性や事実性を検証しない
- 判定：checker は呼出元の任意注入で 既定なし・例外・True 以外は隔離
- 配布：`src/ai_companion/distribute.py:13-16` は global を除外
- 来歴：`src/ai_companion/store/schema.sql:229-236` の provenance は通常の SQLite 行で DB 書込権限者による変更を防止・検出する保証は未確認
- 仕様の区別：FR-20 は暗号学的な改ざん不能性を明記していない 耐改ざん設計と必要な保証水準は未決であり positive 判定の追加必須条件にはしない
- 実装可否：事実源と検証可能な根拠が不足するため AIDD-030 の実判定と AIDD-024 の global 配布は未達

検証案（未実施）

- project 固有情報・秘密値の混入と他 project への漏出
- 根拠の欠落・不正参照・scope 偽装・根拠のない一般化
- checker の欠落・例外・不確実・不正な戻り値
- 根拠の矛盾・失効と再処理時の隔離維持
- 来歴に求める保証の決定後に更新・削除・改変を対象とする検証
- いずれも合成 fixture と一時 DB で実施予定

- 独立レビュー：初回 BLOCKER 0件・MAJOR 2件（調査証拠と範囲の記録不足）を対応
- 再レビュー：BLOCKER 0件・MAJOR 0件・MINOR 1件（存在確認の再現性）を上記の確認方法と結果を追記して対応
- Manager 確認：存在確認・`python3 --version`・`uname -srm` を再実行し上記と一致 `git diff --check` 成功
- 未実施：対象試験・全件試験・外部通信監視 実装変更がないため本調査では試験を実施していない

## 質問

- 質問：安全な判定に使える実在する事実源の名称・運営主体・参照先を提示できるか
- 必要情報：取得対象と利用許可・非機密性と project 非依存性の根拠・安定識別子・版や取得日時・主張と根拠箇所の対応・共有適格性の判断規則・更新と失効の扱い
- 来歴：想定する改変主体と必要な追跡・改ざん検出の保証水準および信頼する管理主体を提示できるか
- 背景：現在の digest と通常 SQLite 行だけでは共有適格性を立証できない 外部事実源の不存在までは証明していない
- 選択肢：候補となる実在事実源と保証水準を提示する（推奨） / 確認できるまで global 隔離を継続する
- 回答（2026-11-22 Hermes）：利用許可・非機密・project 非依存性を確認できる実在事実源の名称・参照先は現時点で提示不可 確認できるまで global 隔離を継続
- 来歴の回答：FR-20 の出所・根拠の追跡を必須とし 暗号学的改ざん不能性は追加の必須条件にしない
- 未決：DB 書込者による改変の検知を求めるかは脅威モデル未決

## 再開時の方針（オーナー承認）

- 外部の独立事実源を必須としない。既存 digest・来歴と複数 project の独立根拠を含め、狭い構造化候補を検討する。
- 自己申告 scope や redaction の成功だけでは肯定しない。不確実な候補は隔離し、人の個別事前承認には戻さない。
- 現行経路の調査では安全な positive は未成立。実現可能な検証計画と合成 fixture による現行の隔離確認を進める。

## 今回の成果

- `docs/research/aidd-034-structured-global-validation.md`：現行経路の制約と、外部事実源必須にしない将来候補・検証計画。
- `tests/test_global_quarantine_regression.py`：一時 DB と合成 fixture による隔離・project 分離の回帰試験5件が成功。
- 独立レビュー：BLOCKER 0・MAJOR 0・MINOR 1。有限 enum でも値自体が機密状態を符号化し得るため、実装時に観測意味と開示適格性を制約し反例を追加する。
- `./scripts/check.sh`：作業ツリーで507件成功。保護対象11ファイルを含む結果であり、HEAD 単独は未検証。
- 構造化候補の実生成・global positive・根拠失効伝播・再処理と migration は未検証。生成主体・観測意味・独立性と開示適格性の根拠が成立するまで隔離を維持する。

## 合成限定モデルの追加結果

**生産用の信頼境界は未成立 隔離を維持**

- 成果物：`tests/global_gate_fixture.py` と `tests/test_global_gate_fixture.py` は閉じた手書き合成 fixture 専用 本番経路から未参照
- 前提：合成値が利用者や project のデータに由来しないという作者性の仮定 合成 positive は実データの公開安全性の証拠ではない
- 限界：別 project ID は識別子の相違だけを示し 根拠の独立性を証明しない
- 対象試験：合成ゲートと隔離回帰の計10件成功
- 独立レビュー：BLOCKER 0件 MAJOR 0件 MINOR 1件 合成識別子の非独立性を上記に記録
- 統合確認：`./scripts/check.sh` 512件成功 保護対象の未コミット11ファイルを含む作業ツリーで実施
- 未検証：生産の生成主体と出所 locator の信頼 開示適格性と複数 project の実在する独立根拠
- 未実装：失効・撤回の伝播と再処理後の復活防止 DB migration 合成モデルで生産状態遷移を保証できないため見送り
- 次の一手：実在する生成境界と開示適格性の成立条件を検討し 失効と migration の安全な設計・検証を別途進める

## 生産境界の再検討結果

- 調査成果：`docs/research/aidd-034-next-boundary.md` 実在する自由文生成経路と開示・独立性・失効・migration の未達条件を記録
- 判定：安全な global positive は未成立 生産隔離を維持し AIDD-030・024・033 に接続しない
- 対象試験：隔離回帰と合成ゲートの計10件成功
- 独立レビュー：BLOCKER・MAJOR・MINOR 各0件
- 統合確認：`./scripts/check.sh` 516件成功 保護対象の未コミット差分を含む作業ツリーで実施 HEAD 単独は未検証
- 未検証：実データの開示適格性と独立根拠 失効伝播と migration の実装・動作
- 次の一手：実在するローカル生成器の観測対象・作者性・入力範囲を特定し 開示可能な値域と拒否側に倒れる extractor の成立可能性を検討

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-22 | 起票 → BACKLOG | Manager | Hermes 判断により AIDD-030 から事実源・来歴検証を分割 |
| 2026-11-22 | BACKLOG → IN_PROGRESS → IN_REVIEW | Manager | 調査と独立レビューを実施 |
| 2026-11-22 | IN_REVIEW → WAITING_DIRECTOR | Manager | 安全な事実源を確認できず具体情報を質問 |
| 2026-11-22 | WAITING_DIRECTOR → BLOCKED | Manager | Hermes 回答：事実源は提示不可 隔離継続 来歴の脅威モデルは未決 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | オーナー承認の方針で外部事実源必須を見直し、実現可能な検証と隔離の回帰確認に着手 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 計画と合成 fixture 回帰試験5件を受領、独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | レビュー重大指摘0件、統合507件成功。実在の安全な候補生成境界と開示適格性は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS → IN_REVIEW → BLOCKED | Manager | 合成限定モデルと独立レビュー 統合512件成功 生産の信頼境界と失効・migration は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | 生産境界・開示適格性・独立根拠・失効と migration の到達可能な安全範囲を再検討 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 境界調査と対象試験10件の結果を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | 独立レビュー指摘0件 統合516件成功 生産 positive と失効・migration は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | オーナー指示によりローカル生成器の境界と extractor の成立可能性を再調査 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 生成境界の調査結果と対象試験を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | 独立レビュー指摘0件 統合516件成功 安全な開示根拠と失効・migration は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | オーナーの継続指示を受け安全な根拠の具体的な実現可能性を検討 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 実現可能性の検討結果と対象試験を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | 独立レビュー指摘0件 統合528件成功 安全な入力・開示根拠・失効と migration は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | 再開指示を受け固定入力と具体的命題の候補を探索 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 固定入力候補の比較を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | 独立レビュー指摘0件 候補の開示根拠と独立性は未成立 |
| 2026-11-24 | BLOCKED → 取り下げ | Manager | 安全境界をスコープ外とするオーナー決定 |

## 完了判定

事実源と信頼境界の根拠、検証案、独立レビュー、残る未決事項。
