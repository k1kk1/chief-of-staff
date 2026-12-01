# 配布用テンプレートの同期

**承認済み設計では `template/` は3つの AGENTS 原本だけを配布する（実装統合前）**

| 配布ファイル | 用途 |
| --- | --- |
| `AGENTS.global.md` | COS home 作業場所の `AGENTS.md` |
| `AGENTS.project.md` | プロジェクト用作業場所の `AGENTS.md` |
| `AGENTS.cos.md` | COS home の個人拡張の雛形 |

- 製品原本は `src/cos_orchestrator/home/` の対応ファイル  `template/` は配布用の実ファイル
- 原本の変更時は対応する3ファイルを同期し、ファイル一覧・内容・リンクの有無をテストで照合する
- 旧 `CLAUDE.md`・`hermes.md`・`.hermes.md`・旧推奨は配布しない  利用者の既存ファイルは削除しない
- 既存の配置先と中断後の扱いは [セットアップ](cos-orchestrator-setup.md#既存の配置先がある場合) を参照
- 現行コード・配布物・同期テストは移行中  上記の構成が現時点で完成しているとは限らない
