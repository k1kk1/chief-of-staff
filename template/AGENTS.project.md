# COS オーケストレーター — プロジェクト用

- 本ファイル（AGENTS.project.md）は編集不可の COS 固有ルールで、Chief Of Staff のリポジトリからプロジェクトの作業場所にシンボリックリンクで配置される。個別ルールは同じ場所の `AGENTS.md` に書く（本ファイルと共通の `../../AGENTS.global.md` への参照行が自動で追加される）。優先順は「AGENTS.md および本ファイル > リポジトリの固有 > 共通」で、本ファイルと競合したら止めて確認する。
- COS Memory：会話は二分木として扱い、必要な過去記憶は利用可能な `memory_*` MCP ツールで参照する。読み込みは MCP サーバー `cos_memory.chat.scope_mcp` を `--scope project --project <slug>` で起動して行う。
- `cos` コマンドの仕様・使い方は `cos --help` や仕様書を参照する。
