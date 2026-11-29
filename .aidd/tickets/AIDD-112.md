# AIDD-112：会話全体を木でたどる

- Status：IN_PROGRESS / Type：feature / 重さ：normal
- 依存：AIDD-111。仕様：`docs/orchestrator/memory-v2.md` §6・§13 M2-2
- 目的：セッション単位の二分木を使い、長い会話全体を予算内のviewでたどる。
- 受け入れ条件：
  1. 合成セッションのviewが会話全体を覆い、指定された文字予算と選択順序を守る。
  2. 予算内の会話では要約を呼ばず、超過した場合だけ枝を畳んで要約し、view描画時は本文表を読まない。
  3. 一時DBの1000メッセージで表示予算と未要約時のfallbackを確認し、要約の独立日次上限20万をMockで確認する。
- 制約：実DB・実ログ・実モデル・ネットワークは禁止。合成fixture・一時DB・Mockで確認。
- 承認：2026-11-29 オーナー承認済みv2仕様。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → BACKLOG | Manager | v2仕様 M2-2、AIDD-111待ち |
| 2026-11-29 | BACKLOG → READY | Manager | AIDD-111をmainへ統合 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeで木の中核実装を開始 |
