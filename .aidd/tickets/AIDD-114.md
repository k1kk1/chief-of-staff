# AIDD-114：各エージェントで毎ターン記憶を受け取る

- Status：BACKLOG / Type：feature / 重さ：normal
- 依存：AIDD-112・113。仕様：`docs/orchestrator/memory-v2.md` §6・§13 M2-4
- 目的：Pi・Claude Code・Codexにv2のviewを渡し、起動指示からindex.md依存を外す。
- 受け入れ条件：
  1. 合成イベントでPiのcontext先頭に対象sessionのviewが入り、空会話でも起動できる。
  2. Claude Code・Codexの合成hookイベントで文字上限と差分反映を確認する。
  3. 合成起動指示に旧index.mdへの依存がない。
- 制約：実hookの登録・変更、実DB・実ログ・実モデル・ネットワークは禁止。Piの偽イベントの実行方法は着手前に確定する。
- 承認：2026-11-29 オーナー承認済みv2仕様。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → BACKLOG | Manager | v2仕様 M2-4、木とMCP待ち |
