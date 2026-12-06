# 配布用テンプレートの同期

**`template/` は2つの製品ルール（`AGENTS.md`）原本だけを配布する**

| 配布ファイル | 用途 |
| --- | --- |
| `AGENTS.global.md` | 全体用作業場所（`~/COS/`）の `AGENTS.md` |
| `AGENTS.project.md` | プロジェクト用作業場所（`~/COS/projects/<slug>/`）の `AGENTS.md` |

- 製品原本は `src/cos_orchestrator/home/` の対応ファイル  `template/` は配布用の実ファイル
- 原本の変更時は対応する2ファイルを同期し、ファイル一覧・内容・リンクの有無をテストで照合する
- 個別ルール `AGENTS.cos.md` はユーザーカスタムファイルのため雛形を配布・自動生成しない（利用者が `~/COS/AGENTS.cos.md`・`~/COS/projects/<slug>/AGENTS.cos.md` に任意で作る）
- 旧 `CLAUDE.md`・`hermes.md`・`.hermes.md`・旧推奨・旧 `AGENTS.cos.md` 雛形は配布しない  利用者の既存ファイルは削除しない
- 配置とルール境界は [セットアップ](cos-orchestrator-setup.md#3-ルール境界と読込順) を参照
