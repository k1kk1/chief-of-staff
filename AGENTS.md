# 開発上の共通ルール

- 着手時に Git 差分を確認し 既存変更と利用者データを保護する
- 同一ファイルの同時編集を避ける
- 外部公開・本番デプロイ・課金・データ消去・破壊的な Git 操作・秘密情報の外部送信は事前にユーザーの承認を得る
- このリポジトリの開発セッションは Orca で管理する
- COS オーケストレーターの開発入口は `docs/requirements.md` と `docs/orchestrator/cos-command-basic-design.md`
- COS の利用手順は `docs/orchestrator/cos-orchestrator-setup.md` を参照し 導入先プロジェクト自身の規則を守る
- Hermes は開発の道具であり 製品の実行時依存にしない ソースやプロンプトのコピー・機械的な翻訳をしない
- 仕様の優先順は `docs/memory/requirements-v1.3.md` → `docs/memory/basic-design-v1.0.md` → `docs/memory/design-rationale-v1.3.md` 推奨案と未検証事項を確定仕様にしない
- 既存の秘匿化・project 分離・取り消しを維持する 利用者の既存 `AGENTS.md`・`CLAUDE.md` を無断で書き換えない
- 製品・利用者データの操作は承認範囲に限定し 従量課金は行わない 日次上限を維持する
- 検証は単体テスト・Mock の自動 E2E・定量計測を基本とし 未実施の検証を明記する 全件確認は `./check.sh`
- 知識は既定で保持し 取り消しはオーナーの指示がある場合だけ行う
