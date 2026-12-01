# COS オーケストレーターの委任ルール

この文書はこのリポジトリでの委任・返却条件を定める。Goal・Context・Constraints・Done when の定義と作成・照合手順は汎用原本 `~/src/agent-skills/work-brief` に従い、ここでは複製しない。

## 委任前

- COS オーケストレーターの作業では `AGENTS.md` と `.aidd/tickets/COS-001.md` を確認し、Git の既存差分・対象プロジェクトの規則・稼働中の適切なセッションを確認する。同じファイルの担当を重ねず、未コミット差分を保護する。
- 依頼の対象プロジェクトと成果物の主目的を分けて確認し、`styles/development.md`・`styles/review.md`・`styles/research.md` から選ぶ。依頼文の語だけで決めず、分類が変わる不明点は確認する。
- brief に対象・既存差分・変更可能な所有ファイル・禁止事項・不可逆操作の停止条件・確認可能な完了条件を明記する。不足や判断待ちを推測で埋めず、承認が必要なら起動しない。
- 既に適切な作業中セッションがあれば役割・作業内容・状態を確認して追記し、重複起動しない。旧手順で起動済みのセッションには新しい指示が自動反映されないため、継続前に新旧の指示差を照合して必要な範囲を明示的に共有する。新規起動時は役割・作業内容・状態が分かる名前を付け、起動結果と指示の到達を確認する。

## 起動

- このリポジトリのCOSオーケストレーター開発では `PYTHONPATH=src python3 -m cos_orchestrator delegate --style <development|review|research> --goal ... --context ... --constraints ... --done-when ...` を使う。選択エージェントは `--agent`、プロジェクト設定、`[functions.delegate]`、`[functions.default]`、既定設定の優先順で決まる。`--model`・`--effort` は設定を上書きする。別プロジェクトはその登録済み入口に従う。
- `python3 -m cos_orchestrator.pi_delegate` は既定エージェントを `pi` にする互換入口であり、汎用契約ではない。
- Task Workspace を使う場合は `docs/orchestrator/workspace-context-contract.md` の条件に従う。通常の委任とTask Workspace経由の委任を混同しない。
- スタイル原本は `config/orchestrator/styles/`、利用者端末の配布先は `~/.cos/local/styles/`。実際の製品形式は維持し、既存の `pi_skill` frontmatter が付いたローカルスタイルは従来どおり扱う。原本にエージェント固有形式を要求しない。
- スタイル選択は作業方法を決めるもので、AIDD固有の役割・台帳・検証規則をCOS作業へ持ち込まない。

## 返却確認

- Done when ごとに達成・未達・未確認を分け、作業担当の根拠と成果を照合する。未確認を達成扱いにしない。
- Task Workspace経由では担当セッションが完了した後に `PYTHONPATH=src python3 -m cos_orchestrator collect --workspace <絶対パス> --session <セッションID>` で返却を記録し、私的な返却ファイルを照合したオーケストレーターだけが `PYTHONPATH=src python3 -m cos_orchestrator verify --workspace <絶対パス> --session <セッションID> --done-when-met yes|no --evidence '<根拠>'` を実行する。確認できない場合は `no` と根拠を記録し、返却本文を公開Overviewへ貼らない。
- 途中でオーナー判断・不可逆操作の承認が必要になったら作業を止めて確認する。未実施の検証は未検証と報告する。

## COS Memory の AIDD 開発との区別

- COS Memory のAIDD開発は、オーナーが選んだ単一の親 Manager とその手順が担当する。AIDDの台帳・チケット更新、4役起動、統合、コミットはCOSオーケストレーター開発の委任担当ではない。
- AIDD Manager は `.aidd/` の運用規則と汎用AIDD原本に従う。COSオーケストレーター開発担当はCOS固有のbriefと所有範囲に従い、両方の運用・検証例外を混ぜない。
