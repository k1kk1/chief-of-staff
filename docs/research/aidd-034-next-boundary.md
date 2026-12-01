# AIDD-034：次の安全境界と検証可能な段階

## 結論

現行コードで実在する候補生成境界は、`review_jobs.propose_skill_patch` が受け取った自由文を再秘匿化して `knowledge_proposals` に記録する経路である。これはレビュー用の自由文候補生成であり、標準化された事実を独立に観測・生成する境界ではない。候補内容、scope、digest は生成主体や分類保証を証明せず、redactor の成功も開示適格性を証明しない。

したがって、この段階で到達可能な安全な positive（自動 global 公開）はない。到達できるのは、既存 global 候補が検証器なし・不確実・失敗時に隔離され、隔離後に再試行しても公開されず、配布 projection から global が除外されることの合成テストによる確認まで。生産 global 公開や AIDD-030/024/033 への接続は行わない。

## 境界の実在性と限界

- `src/cos_memory/store/review_jobs.py:89-138` の `propose_skill_patch` は `candidate_text` を引数で受け、文字数と redaction を確認し、proposal に保存する。候補の生成者・その出力の根拠・型付き事実の観測主体を検証しない。
- 同関数は `evidence_refs` を入力 digest 一件に限定し、`scope` は入力 project または `global` を許す。これは参照の整合性であり、独立した根拠や global 適格性の立証ではない。
- `src/cos_memory/store/knowledge.py:27-104` は再秘匿化、digest の存在、digest project と scope の整合を検査する。global は任意注入 checker が厳密に `True` を返さない限り quarantine され、checker 未指定・例外も肯定にならない。quarantine は先行して記録されるため、後続の checker `True` による再呼出しも早期 return で公開されない。
- 現行 checker の引数は自由文・evidence・project ID。実在する決定的 fact extractor や独立性検査は呼び出し側に存在しない。checker を差し込んで positive を作る試験は、実装されていない境界を仮装するため対象外とする。
- `src/cos_memory/distribute.py:10-33` は global を配布対象にしない。従って既存の保守的隔離と project 配布分離は検査できるが、global positive の安全性を示さない。

## 開示適格性と独立根拠

有限 enum でも値の意味が「この利用者/project は何をした・持つか」を符号化するなら機密性は残る。固定 ID と `pass|fail|unknown` の形式制約だけでは、事実の由来、情報の開示許可、project 非依存性、適用範囲の一般性を保証できない。未知の秘密値を redactor が検出しないこともあり、redaction hit 0 を肯定条件にしてはならない。

複数 project_id は別々の識別子にすぎない。根拠源の独立性には、同一 digest の複製・同一 session/root/source の反復でないこと、各 locator から元記録を確認できること、候補値を決定的に再計算できることが必要。現行 `evidence_refs` 形式と proposal API は単一 digest に制限されるため、これを満たす positive は構築不能。独立性を仮定した合成データは実在する独立根拠の証明にしない。

## 失効・撤回・migration の条件

知識の `revoke` / `exclude` / tombstone は公開済み knowledge の lifecycle を扱うが、根拠 source の失効・矛盾から依存候補を再評価する関係はない（`knowledge.py:118-176`）。既存 quarantine の再公開抑止は候補単位であり、根拠の失効伝播を意味しない。positive 実装前には、根拠識別子から全依存候補を引ける関係、失効・矛盾を永続化する状態、公開の取消しと配布 projection 再生成、失効済み根拠を使う reprocess の復活防止を一体で設計する必要がある。

現行 schema は proposal type の CHECK、単一 digest 中心の evidence JSON、通常の provenance 行（`schema.sql:153-175,229-236`）である。migration の追加は可能でも、まだ保存されていない複数根拠・locator・validator 判定・失効履歴を既存行から復元することはできない。将来 migration の成立条件は、旧 proposal / approval / provenance を損なわないこと、既存 DB と新規 DB の両方で適用・再実行が安全なこと、旧データを positive に昇格しないこと、rollback/reprocess 後も revoke/exclusion/tombstone を尊重すること。具体 DDL/version や migration はこの調査では作らない。

## 到達可能な狭い段階と対象試験

現段階では新たな production 型・checker・schema 変更を加えず、既存の保守的動作だけを対象とする。関連する対象試験 `tests.memory.test_global_quarantine_regression` および `tests.memory.test_global_gate_fixture` を実行し、次を確認する。

1. checker 欠落、False、例外が global proposal を quarantine し、knowledge/provenance/approval を作らない。
2. quarantine 済み候補は後続 checker `True` を与えても公開に遷移しない。
3. 単一 digest 制約が維持され、別 project digest の存在だけで独立根拠扱いしない。
4. project 固有候補・合成秘密が project 間配布に漏れず、global 行も配布対象外。
5. test-only の構造化ゲートが実行時 checker に接続されておらず、合成 positive を生産の保証と誤認しない。

これらは隔離・非漏出の回帰確認であって、開示適格性、独立根拠、失効伝播、migration の証明ではない。対象試験外の広範な試験や実ログ・外部通信・実データ利用は行わない。

## 次段階の入口条件

安全な positive を再検討する前に、まず実在するローカル生成器・その観測対象・作者性と入力範囲を特定し、生成物が利用者/project 由来の情報を含み得るか分類する。続いて、開示可能な値域を仕様化し、拒否側に倒れる決定的 extractor と根拠 locator を合成 fixture で検証する。独立性を実測可能な識別規則に落とし、反復・複製・同一 root の反例で拒否を確認する。その後に限り、依存根拠の失効・矛盾、取消し・projection 更新、reprocess の復活防止を状態遷移試験として設計し、旧 DB を保全する migration 試験を別段階で行う。

いずれかの信頼境界が確認できない間は、global は隔離のままとする。これは個別の人手事前承認へ戻す提案ではなく、安全な自動判定の成立条件が未達であることを明示する。
