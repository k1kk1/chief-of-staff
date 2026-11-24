---
name: task-brief
description: Pi 委任の Goal・Context・Constraints・Done when を着手前と完了時に照合する形式
---
# 委任の4要素

`~/src/agent-skills/work-brief` の4要素を Pi セッションで使う

- Goal：実現する結果と対象
- Context：現状・原資料・判断に必要な背景
- Constraints：変更範囲・保持対象・禁止事項
- Done when：観察可能な完了条件と確認方法

## 着手前

- 4要素と Git の既存差分を確認する
- 不足する要素を推測で埋めない 判断を要する項目は質問に分離する
- 判断待ちの範囲は着手しない 独立した安全な範囲は進められる
- `Constraints` と `AGENTS.md` の防護柵が衝突したら厳しい方を守る

## 完了時

各 Done when に対し `達成条件 / 結果（達成・未達・未確認） / 根拠` を対応付ける
未実施のテストや実行を達成と報告しない
