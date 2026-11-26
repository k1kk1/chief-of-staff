# AIDD-013：P2 マスキング・Triage の境界を堅牢化（m11・m17）

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：Manager が割当
- 関連する仕様 / 依存するチケット：詳細設計 §8.2・§8.4・§13、AIDD-011/012。AIDD-004 の m11・m17。P2
- 目的 / 現状と期待する動作：現行設計のマスク条件、`outcome=unknown`、recurrence、スキップ評価および persisted-output 表現の未解決点を、固定ラベル付きコーパスで評価できるよう明文化・実装する。
- 非対象：LLM 接続/provider 判断（OD-04）、側ファイル本文の無条件読込、コーパスにない入力形式の推測。
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/normalize/`・P2 の新規モジュール・関連テスト・`tests/memory/fixtures/` の必要箇所、本チケット。設計変更は上位要件と矛盾させず、詳細設計の同期を含める。その他は変更禁止。
- 受け入れ条件：
  - 巨大な1行出力と複数行出力のマスク判定が一貫し、`outcome=unknown` の情報を失う場合に安全側へ倒れる。
  - 単独 recurrence の閾値扱いと skip 例の評価が AIDD-012 のラベルで確認でき、希少な訂正/重大エラーを頻度だけで捨てない。
  - `<persisted-output>` の preview と `persistedOutputSize` を区別し、byte_count を根拠なくサイズ値へ置換しない。failed 時に側ファイルを読むかは確定仕様 DD-08（読まない）を維持する。
- 検証コマンド / 想定する結果 / 証拠の保存先：対象マスク/Triage 単体テスト（実装時に指定）と AIDD-012 コーパスの差分評価。結果を本チケットに記録。
- ユーザー承認が必要な判断 / 既存の承認：上位要件を変える品質閾値・データ保持判断が必要なら WAITING_DIRECTOR。OD-04 は不要（決定論的部分）。

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける（main のコミット済み作業ツリー）
- [ ] 動作確認（対象外：CLI に GUI がなく、固定 fixture と一時 DB の動作確認で代替）

## 作業・検証の結果

詳細設計 §7.2・§8.2・§8.4・§13.2 に沿って deterministic な mask/Triage 処理を実装した。1行/複数行を同じ OR 上限で判定し、unknown は本文と ref を保ち、failed でエラー行がない場合は先頭行を残す。通常サイズを含め error 行と signature を抽出し、recurrence は対象区切り外の同一 signature が2セッション以上の場合だけ加点する。単独訂正は保護候補とする。Claude の persisted-output は本文中の preview を処理し、非負整数の `persistedOutputSize` を別キーへ保持する。側ファイルは読まない。parser_version を `claude_code-2` に更新。

検証：`PYTHONPATH=src python3 -m unittest tests.memory.test_mask_triage tests.memory.test_adapter_claude` は56件成功。`PYTHONPATH=src python3 tests/memory/fixture_tools/evaluate_triage.py` は合成4例の期待ラベルと全件一致、false candidate 0、false skip 0。novelty は空の知識ストアとして true。`distinct_error_signatures` は Manager 判断で暫定採用し、異なる error signature 2種類以上を重み2とした。実データでの評価は未実施であり、実測に基づく保証ではない。

追加評価（2026-11-21）：初回の文字列包含評価は話者・順序・call/result の対応を検証していなかったため破棄。イベント assertion に改め、user_message の訂正、call_id で対応した command/outcome 順序、最終 outcome、同一 error line 内の code/意味、反復行数を確認した。元の合成4例は保持。A（無圧縮イベント）/B（mask後イベント）の13 assertion は13/13。意味の逆転、assistant のみの訂正文、command と result の不一致を負例テストで拒否。false skip 0/4、false candidate 0/1。`aggregate_tool_results` を5例の実 payload に呼び出し、§8.3 に従いテンプレートは元本文、triage は mask 後イベントで評価。従来例 `similar_distinct_errors` は保持し、別に先頭2語・行長・類似度条件を揃えた `similar_distinct_errors_shared_prefix` を追加。同ケースでは保護付き出力が E100/E200 を別 template ID に保持し false aggregation 0/2。診断用に error_signature を除いて同 API を実行すると2 occurrence が1 template に統合されることも確認し、保護シグナルが効く評価ケースであることを確認。テンプレート API は5/5例で実行。反復例は41 occurrence（反復40行と別の `OK` 行）を2 templates に集約。C の digest 事実再現は digest 組立がないため未測定。LLM/provider 呼出しがないため token volume は未測定。実ログは読んでいない。数値は合成コーパス上の確認に限られ、閾値は設定していない。

バッチ統合確認（2026-11-21）：独立レビューは MAJOR/BLOCKER 0 件（修正後の再レビュー通過）。`./check.sh` は462件成功。A/B の合成評価・template 統合評価は上記のとおり。C digest の事実再現、token volume、実データ評価は未測定であり、本チケットの完了判定を保留する。

C digest 初回評価（2026-11-21、後段の C 評価整理で更新）：`PYTHONPATH=src python3 -m unittest tests.memory.test_mask_triage` と評価器を実行。A/B の source/mask fact assertion は13/13。C は出力digestに対して検査可能な事実を評価し、2/10 の assertion を再現、10件中の未再現と digest 契約上観測不能な事実をケース別に出力した。候補ラベル付き4ケースのうち3ケースを評価対象とし（false skip 2/3: `similar_distinct_errors`, `similar_distinct_errors_shared_prefix`）、残り1件 `single_correction` は Claude の次ユーザー発話による閉鎖条件が fixture に無く未測定。`novelty` は未提供のため false とし、novelty 成立を仮定しない。候補でない `repeated_harmless_output` は正しく skip（false candidate 0/1）だがdigestが無いためC digest上の3事実は出力されない。`successful_workaround` は候補digestで3 assertions中2を確認、コマンド別の結果対応は §8.5 のdigestキーだけでは表現できず未観測として扱った。テンプレート結果は従来どおり別計測。合格閾値は設定せず、合成fixtureに限る。token volume・実データ評価は未測定。

再調整の初回結果（2026-11-21、後段の C 評価整理で更新）：希少な異種エラー2件の候補性を novelty の有無に依存させないため、§8.4 の暫定 `distinct_error_signatures` 重みを2から3へ変更。C 再評価は `novelty=false` で false skip 0/3、false candidate 0/1、digest 事実6/10。未再現4件中3件は反復無害出力の期待どおりの skip によるもので、事実は mask 済みイベント/template 側に保持される。残る1件は command-result 対応が現 digest 契約から観測不能。Claude `single_correction` は区切り未閉鎖で未測定。2つの異種エラーがある通常データでの誤候補可能性は未評価であり、この重みは合成例に基づく暫定値で実データへの保証ではない。

バッチ統合確認（2026-11-21、AIDD-018 を含む）：対象テスト68件、`./check.sh` 471件成功。AIDD-018 独立レビューはサイズ上限修正後の2周目で MAJOR/BLOCKER 0件。C 評価上の残件（Claude `single_correction` 未測定、command-result 対応の観測不能、digest view と event/template view の区別・segment 横断整合）を解消していないため、本チケットは IN_REVIEW を維持する。

C 評価整理（2026-11-21、segment-local result 契約を反映）：出力の C を `candidate_digest` と `generated_mask_template_views` に分離した。候補 digest の事実 assertion は digest だけで計測し、skip 例はその場で生成した mask event と template 集約 view を別々に報告して、skip を digest の欠落事実として数えない。これらのviewはメモリ上で生成した値で、DBへの保存・再読込は行っていないため永続化は未測定。digest attempts は同一 segment・同一 call_id で一意に対応する結果を `[result=success|failed|unknown]` として評価し、曖昧な ID の対応は unknown とする。複数 digest をまたいだ対応付けはしない。対象テスト18件成功。候補 digest は閉じた3ケースで7/7、false skip 0/3、false candidate 0/1。skip の `repeated_harmless_output` は生成 mask event view で3/3事実、生成 template view は41 occurrence を保持。Claude `single_correction` は訂正を含む末尾 segment が未閉鎖で、閉じた先行 segment は候補でないため digest 候補の有無・事実再現は未測定。生成 mask event view は3/3事実を保持するが、区切りをまたぐ failure/correction/retry を1 digest に結合した評価は行わない。実ログ・token volume は未測定。

独立レビュー修正：§7.2 の `tool_result` 任意キー一覧に `persisted_output_size` を追加し、非負整数のみ保持、preview の `byte_count` と分離する条件を §7.2/§8.2 で統一した（Manager からの MAJOR 指摘）。再レビュー MAJOR「通常サイズ失敗出力で recurrence 用 signature がない」は、サイズ判定前に error 行/signature を抽出し対象経路テストを追加して修正。MAJOR「similar_distinct_errors の false skip」は、Manager 判断のもと暫定 `distinct_error_signatures` signal を§8.4へ追記して実装し、合成コーパスで再評価した。独立再レビューで MAJOR/BLOCKER なし。

残り条件の解消（2026-11-21）

- template view の保存と再読込：新規 `src/cos_memory/store/templates.py` で詳細設計 §8.3 の `log_templates` へ signature 単位で upsert
- 再実行の件数：加算せず置換（冪等 §8.3 に加算の記述なし）
- 対象テスト：`tests/memory/test_template_store.py` 2件成功 `repeated_harmless_output` の41 occurrence を保存・再読込し 定型部分・例・件数・保護した差異の一致と重複なし・例の safe を確認
- Claude `single_correction`・segment 横断の整合：AIDD-018 で評価済み（同チケットの記録を参照）
- mask view の保存と再読込：仕様に保存先の表・列がないため未実施 「## 質問」の Q1

状態遷移：2026-11-20 BACKLOG → IN_PROGRESS → IN_REVIEW（親 Manager 委任・設計同期返却・実装と対象評価返却）。`distinct_error_signatures` は合成4例だけの暫定根拠で、実データ評価は未実施。

## 延期した確認

- template view の部分入力：置換方式のため 部分的な集計を渡すと件数を上書き 複数セッションの累積は未決
- token volume：LLM/provider 呼出しを行わない構成のため未測定。
- 実データ評価：実ログ未使用。合成コーパス評価を実データの保証として扱わない。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| m11/m17 | MAJOR（初回） | `persistedOutputSize` の safe_payload 許可キー欠落 | `persisted_output_size` を optional payload 契約に追加し preview byte 数と分離 | Manager 報告：再レビューで重大指摘なし | 1 |
| m11 recurrence | MAJOR（再レビュー） | 通常サイズの failed 本文で `mask_tool_result` が早期 return し `error_signature` がなく、triage が recurrence を数えられない | サイズ判定前に error 行/signature を付与。mask → triage の実経路テストを追加 | 独立再レビューで MAJOR/BLOCKER なし | 1 |
| corpus skip | MAJOR（再レビュー） | `similar_distinct_errors` が期待候補なのに skip | 当初 `distinct_error_signatures`（異なる署名2種類以上、重み2）を採用。C digest 評価では novelty 未提供のため再度 skip となり、Manager 指示で重み3へ暫定調整 | 合成5例で novelty=false 再評価：false skip 0/3、false candidate 0/1、C digest 6/10。実データ評価は未実施 | 2 |
| 2026-11-21 バッチ | MINOR 2件のみ | 評価器の note と `missing_context` の実値の食い違い・同値のテスト未固定（AIDD-018 側） | 恒久ルールにより後回し | BLOCKER/MAJOR 0件 | 0 |
| A/B + template corpus | MAJOR/BLOCKER なし | A/B 13 assertion と5例の template 統合評価 | template 保護を含む合成5例を評価し、A/B 13/13、false aggregation 0/2 を確認 | 修正後の独立再レビュー通過。`./check.sh` 462件成功 | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-20 | BACKLOG → IN_PROGRESS | 担当サブエージェント | 親 Manager 委任 |
| 2026-11-20 | IN_PROGRESS → IN_REVIEW | 担当サブエージェント | 詳細設計同期・実装と対象評価返却 |
| 2026-11-21 | IN_REVIEW 維持 | Manager | 残り3条件のうち mask view の保存先が仕様にない（Q1） |
| 2026-11-21 | IN_REVIEW → DONE | Manager | Q1 の回答（mask view は都度生成） |

## 質問

Q1 mask view の永続化確認の扱い

- 概要：mask view の保存先が仕様にないため 完了条件の決め方が必要
- 詳細：詳細設計に mask view を保存する表・列はない 近いのは `events.safe_payload` の列コメント「P2 はマスク済み」（`src/cos_memory/store/schema.sql:62`）だけ 保存済みの安全な表現は `digests.safe_digest` と `log_templates`（今回で保存・再読込を確認済み）
- 提案：mask view は都度生成とし 永続化確認の対象を `digests.safe_digest` と `log_templates` に限定 回答が「はい」なら AIDD-013・018 を DONE に変更（スキーマ・データの変更なし）
- 回答（2026-11-21 オーナー）：提案のとおり 都度生成とし 永続化確認の対象は `digests.safe_digest` と `log_templates`

## 完了判定

**DONE（2026-11-21）Q1 の回答で mask view は都度生成と確定し 残り条件を解消**

達成

- 受け入れ条件①〜③：確認済み（前回までの記録のとおり）
- template view の DB 保存・再読込：`tests/memory/test_template_store.py` 2件成功
- Claude `single_correction`・segment 横断の整合：AIDD-018 で評価済み
- 統合確認：`./check.sh` 478件成功
- 独立レビュー：BLOCKER/MAJOR 0件
- mask view：保存対象外（Q1 の回答） 永続化は `digests.safe_digest` と `log_templates` で確認済み

未確認

- token volume・実データ評価（合成コーパスに限る 実ログの適合性は保証しない）
