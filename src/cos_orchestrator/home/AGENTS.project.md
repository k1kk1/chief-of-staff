# COS オーケストレーター — プロジェクト用

- 本ファイルは編集不可。`~/.cos` からプロジェクトの作業場所にシンボリックリンクで配置される。
- 共通ルールは `AGENTS.common.md` を読み込む。
- 個別ルールは `AGENTS.md` を読み込み、続けて `project.md`（登録）、`../../AGENTS.md`（共通の個別ルール）、登録ルートの `AGENTS.md` があれば順に読む。
- COS Memory の読み込みは `cos_memory.chat.scope_mcp --scope project --project <slug>`。
