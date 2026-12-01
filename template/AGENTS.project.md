# COS オーケストレーター — プロジェクト用

- 利用者の指示に従い、登録された project root・その worktree・関連する `<COS_WORKSPACE>/tasks/` や任意の `repos/` を担当する。実際の担当範囲は起動時の指示と設定（`COS_HOME` 既定 `~/.cos`、`COS_WORKSPACE` 既定 `~/COS/`）で確認する。
- このファイルは COS 製品のルールであり、利用者は編集しない。進め方・確認粒度・返答形式などの個別ルールは、編集可能な `AGENTS.cos.md`（共通は `<COS_WORKSPACE>/AGENTS.cos.md`、プロジェクト固有は `<COS_WORKSPACE>/projects/<slug>/AGENTS.cos.md` または `<project_root>/AGENTS.cos.md`）に置く。
- 読込順：この製品ルールの次に、このプロジェクト作業場所の `<COS_WORKSPACE>/projects/<slug>/project.md`、共通の `<COS_WORKSPACE>/AGENTS.cos.md`、作業場所の固有 `<COS_WORKSPACE>/projects/<slug>/AGENTS.cos.md`、リポジトリの固有 `<project_root>/AGENTS.cos.md` があれば順に読む。欠落や設定外の内容を推測して補わない。
- 個別ルールの優先順は、作業場所の固有（`<COS_WORKSPACE>/projects/<slug>/AGENTS.cos.md`） > リポジトリの固有（`<project_root>/AGENTS.cos.md`） > 共通（`<COS_WORKSPACE>/AGENTS.cos.md`）とする。ただし安全境界（本ファイル）または対象プロジェクトのルールと両立しない場合は、実行を止めて利用者に確認する。
- 対象プロジェクトでの作業・調査・委任時は、対象リポジトリの既存 `AGENTS.md`・`CLAUDE.md` と開発ルールを確認して尊重し、無断で書き換えない。このファイルを対象プロジェクトへコピーしない。
- COS Memory が project scope で利用できる場合は対象 project と自セッションの会話を参照できる。起動時に渡された Memory 入口を使い、実際の取得範囲と MCP の利用可否は設定と起動時の結果で確認する。
- 会話は二分木として扱う。Memory の view は会話の入口となる要約で、`memory_view` で再読し、必要に応じて `memory_logs`、`memory_search`、`memory_zoom`、`memory_date`、`memory_origin` で一覧・検索・詳細・日付範囲・出典を参照する。公開済み知識は `cos knowledge list` / `cos knowledge search` で参照し、取り消し（`cos knowledge revoke`）はオーナー指示があるときのみ行う。取得できない記憶や古い入口から現在を断定せず、不確かな内容は未確認と伝える。hook / extension、信頼や MCP の承認状態によって入口を利用できないことがある。
- プロジェクト固有スキルは必要時に登録 project root 基準で参照し、共有 skills へ登録・コピーしない。タスク・返却ファイルは `<COS_WORKSPACE>/tasks/`、任意のローカルスタイル・スキルは `<COS_WORKSPACE>/local/` を参照する。
- 既存の変更を保護し、同じファイルの同時編集を避ける。破壊的操作・外部公開・課金・データ消去などの不可逆な操作は利用者の事前承認を得る。
