---
name: pi-delegation
description: Use when consulting the owner and delegating development, review, or research to Pi in this project.
---

# Pi への作業別委任

1. `AGENTS.md` と `.hermes.md` を読む。Git の既存差分と稼働中の Pi セッションを確認し 編集ファイルの所有が衝突しないようにする。
2. 成果物の主目的に応じ `.hermes/styles/development.md`・`review.md`・`research.md` のいずれかを読む。目的をキーワードで決めず 不足するオーナー判断は質問する。
3. Goal・Context・Constraints・Done when を埋める。対象・既存差分・不可逆な操作の停止条件・検証可能な完了条件を明記し 未確認事項を補わない。
4. `python3 scripts/pi-delegate.py --style <development|review|research> --goal ... --context ... --constraints ... --done-when ...` で新しい Pi セッションを起動する。既に適切な作業中セッションがある場合は相手を確認して追記し 重複起動しない。
5. セッションの役割・作業内容・状態が分かる名前を付け prompt 到達と結果を確認する。Done when ごとに達成・未達・未確認を分ける。

スタイルは管理役の選択基準と Pi スキルへの対応を定める。Pi の実行手順は `.pi/skills/` を正本とし ここに複製しない。AIDD 内の切り出し・統合・台帳更新は Pi Manager の担当であり Hermes は肩代わりしない。自動作成する Hermes スキルは `~/.hermes/skills/` に置く。
