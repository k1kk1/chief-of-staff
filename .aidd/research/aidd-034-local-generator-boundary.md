# AIDD-034：ローカル生成器の観測境界と開示可能性

## 結論

確認した候補生成器は `review_jobs.save_skill_patch_candidate` に渡される `candidate_text` である。生成者は関数の契約上特定されず、review/provider 層の `Provider.complete(prompt) -> str` は実在する生成インターフェースだが、`make_provider` は `none` とテスト専用 `fake` のみを許可し、外部 provider は未実装である（`src/ai_companion/review/provider.py:1-38`）。従って現行経路で確認できるのは「呼出元が渡した自由文を再秘匿化して候補保存する」ことまでで、生成文の作者性・根拠・機密非該当性は証明されない。global positive は成立せず隔離を維持する。

## 実際に観測・処理されるもの

- `src/ai_companion/review/skill_patch.py:57-61` は context と `candidate_text` を組み合わせ、文字列の候補を作る。ここに固定事実の extractor はない。
- `src/ai_companion/store/review_jobs.py:83-138` は候補文（最大8000文字）を受け、redactor が変更した場合または hit があれば拒否する。根拠は厳密に当該 job の digest 一件、scope はその digest の project または `global`。summary も呼出元由来の自由文。redaction 無しは検出結果にすぎず未知の秘密・project 情報が無いことの証明ではない。
- `src/ai_companion/store/review_jobs.py:180-231` の `finish_review_job` は保存候補を `publish_proposal` に渡すが eligibility checker は注入しない。`src/ai_companion/store/knowledge.py:75-84` は global を checker が無い・失敗・厳密な True でない場合 quarantine する。
- 上流観測の adapters は生成器ではなく、ローカル会話ログを正規化する。Claude adapter はユーザー/assistant 発話、tool 入出力等を観測し（`src/ai_companion/adapters/claude_code.py:85-120` 以下）、tool output/body や cwd を含み得る。Codex adapter はユーザー発話の provenance が欠損・混在なら quarantine する一方、assistant/tool 結果等を正規化する（`src/ai_companion/adapters/codex.py:240-268`）。どちらも利用者・project 由来の内容を含み得る入力であり、標準テスト結果だけに閉じたソースではない。
- Provider の fake 固定応答はテスト用で、実行時生成器や独立事実源とみなせない。候補文がモデル由来でも、候補本文の内容だけから作者性・fact・適格性は判定できない。

## 開示可能値域と extractor

現状コードから安全に開示できる値域を肯定する根拠は確認できなかった。有限 enum（例 `pass|fail`）だけでも、元データが利用者/project の状態を表すなら機密・局所情報を符号化する。許可値域を定義するには、固定された検査 ID とその仕様、記録を作る主体、観測対象が合成/標準 fixture に限定される保証、元記録 locator と決定的再計算方法が先に必要。いずれも現行候補保存 API にない。

決定的 extractor を作るなら、自由文・LLM 要約を入力とせず、明示 allowlist による構造化ローカル標準検査記録のみを解析する。欠損・未知バージョン・余分なフィールド・root/source の不一致・未承認検査 ID・秘密/識別子を含むフィールド・locator の解決不能・値の再計算不一致は全て拒否（quarantine）。redactor hit 0、自己申告 `scope=global`、別 project ID、candidate のハッシュは positive 根拠にしない。現行経路にはこの extractor も、拒否側動作を生産経路で検査する試験も存在しないため、実装可能性は設計候補に留まり、安全な positive の成立とはしない。

## 反例と失効・migration

具体的反例：同じ `check.alpha=pass` の文でも、一方が公開仕様の固定 fixture の結果、他方が特定 project の非公開 test/環境・個人情報を含む実行結果なら値の見かけは同一でも開示適格性は異なる。さらに同じ digest を複製して異なる project ID に結び付けても独立根拠にならない。現行 proposal API は根拠一件を強制するため、複数 project の実根拠を表現・独立性検証する以前の段階である。

失効は現行の `revoke`/`exclude` 等が公開済み knowledge の状態を操作するもの（`src/ai_companion/store/knowledge.py:118-176`）で、根拠 source の失効から依存候補を列挙し、公開取消し・配布再生成・再処理後も復活を防ぐ関係はない。migration 機構自体は存在する（`src/ai_companion/store/migrate.py:101-129`）が、既存 schema の単一 digest 根拠を複数 locator・validator 判定・根拠状態に変換する情報は保存されていない。migration を安全に成立させるには新規の根拠 relation と失効状態、旧行を positive に昇格しない規則、既存/新規 DB の適用・再実行・再処理/rollback 試験が必要。今回は DDL・migration・失効伝播を実装・実行していない。

## 対象試験

`PYTHONPATH=src python3 -m unittest tests.test_global_quarantine_regression tests.test_global_gate_fixture`：10件成功。合成回帰は checker 欠落/false/例外での隔離、隔離後 checker true でも公開されないこと、複数 digest ref 拒否、合成秘密と project/global 配布の遮断を確認する。synthetic gate の positive は閉じた手書き fixture 内だけで、本番経路に接続されていない。実ログ・秘密・外部通信は使っていない。よって試験結果は生産生成器の安全性、独立根拠、失効または migration を証明しない。

## 判定

global の隔離を継続し、AIDD-030/024/033 の global 経路へ接続しない。次に必要なのは、仕様固定された非 project 由来の標準入力と生成主体の明示、値域の開示根拠、locator を検証する fail-closed extractor、実根拠の独立性規則である。これらが示されるまでは肯定条件を推測で補わない。
