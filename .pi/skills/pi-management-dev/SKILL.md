---
name: pi-management-dev
description: COS オーケストレーターの委任・返却経路を開発する Pi 用スキル
---
# COS オーケストレーターの開発

- 最初に `.hermes.md` と `AGENTS.md`、`.pi/skills/task-brief/SKILL.md` を読み、Goal・Context・Constraints・Done when と既存差分を照合する。
- 対象は COS オーケストレーターの運用・委任・返却の成果物。指定された所有ファイルだけを変更し、必要な対象テストを実行して根拠を返す。
- COS Memory の AIDD 親 Manager ではない。`tickets/aidd/` の台帳・チケットを変更しない。AIDD チケットの切り出し、4役の起動、統合、コミットを肩代わりしない。COS Memory の開発が必要ならオーナーが選んだ親 Manager セッションへ戻す。
- 不可逆な操作は進めず、オーナー判断が必要なことを COS オーケストレーターへ返す。未実施の検証は「未検証」と明記する。
