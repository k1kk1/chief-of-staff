---
name: pi-delegation
description: Use when consulting the owner and delegating development, review, or research to Pi in this project.
---

# Pi への作業別委任

1. `AGENTS.md` と `.hermes.md` を読む。Git の既存差分と稼働中の Pi セッションを確認し 編集ファイルの所有が衝突しないようにする。
2. 対象プロジェクトと成果物の主目的を別々に確認し `.hermes/styles/development.md`・`review.md`・`research.md` のいずれかを読む。依頼文のキーワードだけで決めず 判断が変わる不明点は質問する。対象固有の開発手順は対象のルールで確認する。
3. Goal・Context・Constraints・Done when を埋める。対象・既存差分・不可逆な操作の停止条件・検証可能な完了条件を明記し 未確認事項を補わない。
4. このリポジトリの Pi 経路を選んだ場合は `PYTHONPATH=src python3 -m cos_orchestrator.pi_delegate --style <development|review|research> --goal ... --context ... --constraints ... --done-when ...` で新しい Pi セッションを起動する。別プロジェクトは登録された入口を使う。既に適切な作業中セッションがある場合は相手を確認して追記し 重複起動しない。
5. セッションの役割・作業内容・状態が分かる名前を付け prompt 到達と結果を確認する。Done when ごとに達成・未達・未確認を分ける。
6. Task Workspace を使った場合は Pi が `done` になってから `PYTHONPATH=src python3 -m cos_orchestrator.pi_task_return collect --workspace <絶対パス> --session <PiセッションID>` で返却を記録する。表示された私的な返却ファイルを読み、成果物と根拠を自分で照合してから `PYTHONPATH=src python3 -m cos_orchestrator.pi_task_return verify --workspace <絶対パス> --session <PiセッションID> --done-when-met yes|no --evidence '<確認した根拠>'` を実行する。未確認を `yes` にせず 確認できなければ `no` と根拠を記録する。返却本文を公開の Overview に貼らない。

スタイルは COS オーケストレーターの選択基準と Pi スキルへの対応を定める。Pi の実行手順は `.pi/skills/` を正本とし ここに複製しない。COS Memory の AIDD 切り出し・統合・台帳更新はオーナーが選んだ親 Manager セッションの担当であり COS オーケストレーターは肩代わりしない。自動作成する Hermes スキルは `~/.hermes/skills/` に置く。
