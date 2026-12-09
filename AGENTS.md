# AGENTS.md — Chief of Staff (`cos`) 開発ルール

## 1. コンセプト

**Chief of Staff (`cos`)** は、AI エージェントへの作業依頼（COS オーケストレーター）と全セッションの会話記憶の再利用（COS Memory）を、最小の 10 コア機能で提供するツールである。

- **COS オーケストレーター**: 全体またはプロジェクト単位の作業場所で依頼を整理し、作業エージェントへ委任し、返却を完了条件と照合して報告する。プロジェクトとタスクの作成・worktree・起動・状態の記録は `cos project`・`cos task` が決定的に行い、Herdr App などの画面操作はホスト側の連携層（cos-herdr-app の `herdr-cos`）が `--json` の契約を介して行う。
- **COS Memory**: 許可されたプロジェクトの会話を秘匿化して二分木で保存し、`memory_*` MCP ツールと `learn`（知識化）で次のセッションへ受け渡す。
- **中立・非制限**: `cos` は汎用的な会話記憶・オーケストレーション基盤である。特定のエージェントやツールの用途を制限・禁止するルール（例：「委任先専用」）や特定ワークフローへの強制を、製品ルール・コード・仕様へ持ち込まない。

## 2. 配置とルール境界

### `~/.cos`（内部設定・DB）と `~/COS`（作業場所・ルール）の分離

| 場所 | 変数（既定） | 役割 | 置くもの |
| --- | --- | --- | --- |
| `~/.cos/` | `COS_HOME` | 設定・DB・内部データと製品ルールの原本 | `config.toml`、`memory.toml`、`cos.sqlite3`、`redact.key`、`lock`、`backups/`、`logs/`、`state/`、`AGENTS.global.md`、`AGENTS.project.md`、`AGENTS.common.md` |
| `~/COS/` | `COS_WORKSPACE` | 人間向けの作業場所とルール | 全体用 `AGENTS.md`（個別ルール）、`AGENTS.global.md`（製品ルールへのリンク）、`projects/<slug>/`、全体用タスクの `tasks/<task>/`（`cos task --global` が作る・worktree なし） |

- `~/.cos/` にはプロジェクトフォルダ・個別ルール（`AGENTS.md`）・`tasks/` を置かない。旧 `~/.cos-memory` / `AI_COMPANION_HOME` へのフォールバックは廃止する。
- プロジェクト用作業場所は `~/COS/projects/<slug>/` とし、`AGENTS.md`（個別ルール）、`AGENTS.project.md`・`AGENTS.common.md`（製品ルールへのリンク）、`project.md`（登録・概要）、任意の利用者管理 `repos/`、タスク記録と worktree の `tasks/<task>/`（`cos task new` が作る `task.json` と `worktrees/<repo>/`）を置く。作業場所と `project.md` は手で作るか `cos project new` で作る。

### 製品ルールと個別ルールの境界

- **製品ルール（`AGENTS.global.md`・`AGENTS.project.md`・`AGENTS.common.md`・編集不可）**: 原本を `~/.cos` に置き、`cos` が各作業場所へ同名でシンボリックリンクを張る。書くのは COS の機能とルールの読み込みに関することだけとする。
- **個別ルール（`AGENTS.md`・利用者が作成・編集）**: 各作業場所に置く利用者のルールで、進め方やプロジェクトの構成を定める。無ければ `cos` が雛形を置き、製品ルールへの参照行が無ければ追加する。利用者の内容は上書きしない。
- `AGENTS.cos.md` は廃止した。旧方式からの移行はコマンド側では行わず、移行スキル `cos-rules-migration` の手順に従う。

## 3. 設計原則

1. **機能を最小コアに絞る**: `cos` / `cos start`、`cos status`、`cos chat sync | view | mcp`、`cos learn`、`cos knowledge list | search | add | revoke`、`cos hook`、`cos schedule`、`cos backup`、`cos project new | list | show`、`cos task new | list | show | start | resume | update | done | clean` の 10 コア機能に集中し、それ以外の周辺機能・旧経路を残さない。
2. **一意仕様で分岐と確認を無くす**: ルール配置の置換/追記二択や退避・回復分岐、対話セットアップ、ホストや旧バージョンの互換分岐を持たず、単一の決定的な仕様で実装する。
3. **設定ファイル原本主義を守る**: `~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md` は原本ファイルを直接編集する（`cos setup`・`cos init`・`cos restart` 等は持たない）。`project.md` と作業場所は `cos project new` が無いときだけ作り、既存は上書きしない。`memory.toml` への追記は `cos project new --memory` を明示したときだけ行い、書く前に `~/.cos/backups/` へ控える。DB と `redact.key` は Memory コマンド初回実行時に自動初期化する。
4. **テストも最小コアに絞る**: 単体テスト・Mock の自動 E2E・定量計測を 10 コアの仕様に合わせて維持し、廃止した分岐や互換経路のテストを残さない。
5. **一時方針（開発中）**: 承認済みの変更では後方互換性を気にせず、壊れた配置物や旧版設定は無理に修復せず新版で再配置して解決する。
6. **重複と残骸を残さない**: 既存機能・既存構造と役割が重なる仕組みを増やさず、未使用コードや廃止済み設定・スキーマ名残を整理して保つ。
7. **未対応と禁止を混同しない**: あるエージェントやツールで自動起動・hook 連携などが未実装でも「禁止仕様」へ昇格させず、「未対応（手動設定または将来の対応対象）」として記す。製品が利用者の選択肢を狭めるのは安全境界に必要な場合に限る。

## 4. 外せない制約と開発検証

- 着手時に Git 差分を確認し、既存の変更・利用者データ・設定および導入先プロジェクトの `AGENTS.md` / `CLAUDE.md` を保護する（無断消去・上書き禁止、同一ファイルの同時編集禁止）。
- 秘匿化・project 分離・知識の保持（取り消しはオーナーの指示がある場合のみ）を維持する。
- モデル利用はサブスクリプション内に限定し、従量課金は行わず、日次上限（200,000 トークン）を維持する。
- Hermes は開発の道具または会話の入力元になり得るが、製品の実行時依存にしない。ソースコードやプロンプトのコピー・行単位の移植・機械的翻訳を禁止する。
- 依頼外の機能削減・対応エージェント/ツールの除外・利用制限をコードや正本文書へ追加する変更は、必ず事前にオーナーの承認を得る。
- 外部公開・本番デプロイ・課金・データ消去・破壊的な Git 操作・`git push`・秘密情報の外部送信・本番 `~/.cos/`（DB・設定・`launchd` 定期実行）の変更・worktree やブランチの削除は、事前にユーザーの承認を得る。`cos task clean` は既定で削除の計画を示すだけで、承認後の `cos task clean --yes` を承認の手段とする（未マージのブランチは消さない）。
- 開発セッションの管理ツールは特定しない。並列でコードを変更する場合は個別 `git worktree` で同時編集を避け、独立した検証を経て統合する。
- 検証は `./check.sh` を基本とし、未実施の検証は必ず明記する。開発中の実データ検証では時刻（定期実行・日次上限の戻り）を待たず、本番 `~/.cos/`（DB・設定）を `mktemp -d`（`0700`）へ複製して小さく実行し、終了後に一時ディレクトリを削除して本番無変更を確認する。本番の `cos schedule` は確認済み経路のみに使う。

## 5. 仕様の正本（現行6文書）

仕様の優先順・参照先は以下の 6 文書とする（推奨案・未検証事項を確定仕様として扱わない）。

1. `docs/requirements.md` — 製品全体の要件（目的・10 のコア機能・制約）
2. `docs/orchestrator/cos-command-requirements.md` — `cos` コマンドの要件
3. `docs/orchestrator/cos-command-basic-design.md` — `cos` コマンド・オーケストレーターの基本設計
4. `docs/orchestrator/cos-project-task-design.md` — `cos project`・`cos task` の基本設計と連携層への JSON 契約（`task.json`・終了コード・ロック）
5. `docs/memory/requirements-v1.3.md` — COS Memory の要件定義書（`docs/memory/design-rationale-v1.3.md` は設計根拠の参考記録）
6. `docs/memory/basic-design-v1.0.md` — COS Memory の基本設計書

導入方法・設定ファイルの原本例・日々の利用手順は `docs/orchestrator/cos-orchestrator-setup.md` を参照する。
