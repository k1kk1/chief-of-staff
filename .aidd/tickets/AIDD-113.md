# AIDD-113：MCPで別セッションの記憶を探して開く

- Status：DONE / Type：feature / 重さ：normal
- 依存：AIDD-111。仕様：`docs/orchestrator/memory-v2.md` §6・§13 M2-3
- 目的：index.mdを使わずMCPの道具から対象sessionを探し、木や参照をたどる。
- 受け入れ条件：
  1. 仕様のMCP道具6種を偽クライアントから呼び、合成データに対する応答を確認する。
  2. 別logのview・zoomと、委任・返却からworker logへの参照をたどれる。
  3. project外のlogが指定されたスコープに現れない。
- 制約：実DB・実ログ・実モデル・ネットワークは禁止。合成fixture・一時DB・Mockで確認。
- 結果：6道具とstdio入口、木への接続、project範囲と本文表を読まない一覧・viewを実装。独立再レビューで重大指摘0、mainで全1104件成功。新しい知識由来はAIDD-116の表が存在する場合に読み取る契約であり、実MCPクライアント・実DB・実ログは未検証。
- 承認：2026-11-29 オーナー承認済みv2仕様。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → BACKLOG | Manager | v2仕様 M2-3、AIDD-111待ち |
| 2026-11-29 | BACKLOG → READY | Manager | AIDD-111をmainへ統合、先にMCP入出力を計画 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeで仕様と実装範囲を計画 |
| 2026-11-29 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 独立レビュー・修正とmain全1104件成功 |
