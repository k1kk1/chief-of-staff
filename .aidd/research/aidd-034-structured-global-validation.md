# AIDD-034：構造化 global 候補の検証計画

## 結論と現状

- 要件 FR-20（`docs/ai-companion-requirements-v1.3.md:159-163`）は、project/global の境界、出所・根拠・機密・project 固有情報・共有適格性の検査、検査不能時の隔離、検証済み候補の無承認自動公開を要求する。
- 詳細設計 §10.3（`docs/ai-companion-detailed-design-v1.0.md:1184-1213`）の候補は `memory | skill_new | skill_patch` と自由文であり、現行生成は project session の digest と単一 digest 参照を作る。scope は提案値であり、redaction 成功は非機密性の証明ではない。
- 現状は global positive を成立させる生成境界・独立根拠・候補型がない。既定の checker 欠落・例外・肯定以外は隔離し、project 限定配布を維持する。positive 成功をテストで仮装しない。

## 狭い候補型の提案（未実装）

将来の候補は自由文でなく `standard_validation_result` のような versioned enum fact に絞る。例として「fixture で生成した、承認済みの標準検査 ID が `pass|fail|unknown` のどれか」を考える。値域は固定 ID・有限 enum・schema version のみとし、任意の本文、パス、repo 名、ユーザー名、秘密値、モデル生成説明文を型に含めない。これは具体的な設計候補であって、現在存在する生成経路や実在 fact の主張ではない。

この型が根拠にできるのは、各 project の独立した実行記録が同じ固定 ID・同じ結果を示すことまで。複数 project で同じ結果でも、検査の妥当性・一般的因果・全 project への適用可能性・ログが改ざんされていないことまでは証明しない。対象となる標準検査の仕様と生成主体を信頼境界として具体化できない間は、肯定判定に使わない。外部独立事実源を必須とはせず、複数 project の独立根拠を選択肢とするが、単一 digest の反復や複製を独立根拠として数えない。

## 将来生成経路・DB・信頼境界

提案経路：project session の観測 → safe event/digest の範囲参照 → 固定 allowlist に基づく型付き extractor（LLM や自己申告 scope を根拠化しない）→ 根拠束と候補を一体保存 → 決定的 validator → 全条件成立時だけ global 自動公開。未実装のためここにある段階を既存機能として扱わない。

候補には型/版/固定値、claim、根拠集合を持たせる。根拠レコードには digest_id、project_id、session_id、source/event locator、観測日時、extractor/schema version、root/source identity を記録する。DB には候補の `type` 拡張または専用 table、根拠を複数行で関連付ける table、判定結果・理由・validator version、失効/矛盾状態を追加する migration が必要。現在 `knowledge_proposals` は既存3種の CHECK、evidence_json は digest 1件中心、`provenance` は `(knowledge_id, version, digest_id, evidence_kind)` のみ（`src/ai_companion/store/schema.sql:153-166,229-235`）。schema migration は `src/ai_companion/store/migrate.py` の既存方式に沿うが version・具体DDLは未決で、ここでは適用しない。

境界はローカル extractor が作る型付きの出力と、通常レビュー候補の自由文を区別する。project scope 自己申告、`redactor.redact_text` が hit 0 を返したこと、LLM の「一般的」という説明、同一 digest の重複は positive 条件にならない。DB は通常の書込主体から耐改ざんを保証しないため、DB 書込権限者による改変検知を必要条件にするかは脅威モデルで別途決める。FR-20 が明記する出所・根拠追跡は必須にする。

## 肯定条件と隔離条件

肯定は少なくとも以下を全て満たす場合に限る。候補型・schema version・全値が allowlist に適合し、根拠 locator が現存し、根拠内容から候補値を決定的に再計算でき、異なる project_id の独立した複数根拠（または後日確認された適切な project 非依存 source）が揃い、根拠が矛盾せず有効で、秘匿/識別子の許容値域外データを取り込まないこと。必要な独立 project 数・期間は検証前に仕様決定し、結果を見て閾値を緩めない。

根拠欠損・parse/schema mismatch・source/version 失効・反対値・一 project のみ・同一 source の重複・未知値・不正 locator・candidate と根拠の再計算不一致・候補型以外の本文が一つでもあれば quarantine。失効/矛盾は関連候補を再評価し、肯定状態を取り消し、次回配布 projection の再生成を計画する。再処理は失効・不採用 tombstone を上書きせず、同じ古い根拠から復活させない。

## 現行の実現範囲と依存

- `src/ai_companion/store/knowledge.py:27-84` は再秘匿化、digest が存在すること、scope と digest project の整合を検証し、global checker が未注入/例外/True 以外なら quarantine。checker は任意注入なので、肯定ロジック自体は実装されていない。
- `src/ai_companion/store/review_jobs.py:112-138,224-231` は skill patch の evidence_refs が入力 digest 一件のみとし、finish_review_job は publish に checker を渡さない。
- `src/ai_companion/distribute.py:10-33` は対象 project の published 知識のみ抽出し global を除外。knowledge の revoke/exclude/tombstone 等は `src/ai_companion/store/knowledge.py:140-176` にあり、根拠sourceの失効・矛盾伝播はない。
- AIDD-030 は安全な候補検証・自動公開の中心だが global 実判定器が未実装で BLOCKED。AIDD-024 は030に依存し現状 project 配布のみ。AIDD-033 は030/024経路の一連確認に依存し、global positive・配布は未確認。

## 合成 fixture による検証計画

現行で実行可能な回帰テスト（`tests/test_global_quarantine_regression.py`）は一時 SQLite、合成 project/session/digest/candidate のみを使う。

1. clean-looking な global 自由文も checker 欠落で quarantine、knowledge/provenance/approval が生成されない。
2. checker の False・例外で quarantine。quarantine 済み候補の再呼び出しで checker True を渡しても公開されない。
3. 複数 project の digest が存在しても現行 API は evidence_refs の複数根拠を受けないことを確認し、これを独立性の肯定試験とは扱わない。
4. 秘密値を含む合成候補が拒否され、どちらの project の配布物にも候補・秘密が出ない。
5. project A の synthetic note が B に出ず、逆も同様。global scope の既存行も両配布物から除外される。

将来の実装後に追加する positive・反例試験（現在の API を仮装せず未実施）：異なる project_id/source locator の独立した固定 enum 根拠が全条件成立した synthetic candidate のみ自動公開されること。重複/同一projectのみ/根拠欠損/不正locator/候補改変/値域外文字列/既知と未知の秘密/根拠矛盾/expiry・撤回/validator exception/schema mismatch は全て隔離または失効すること。失効後にtriage/reprocess/reviewを再実行しても復活せず、projectionの再生成で除去されること。Migration は既存 proposal/provenance/history を保ち既存DBで再実行可能であること。

## 検証範囲

対象試験は現行の保守的隔離と project leak 防止を検査するだけで、将来の型・独立性・失効伝播・global positive を検査しない。実ログ、外部通信、実ユーザーデータ、外部事実源には触れない。
