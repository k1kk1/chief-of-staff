# AGENTS.md — Chief of Staff (`cos`) 開発ルール

## 1. コンセプト

**Chief of Staff (`cos`)** は、AI エージェントへの作業依頼（COS オーケストレーター）と全セッションの会話記憶の再利用（COS Memory）を、最小の 8 コア機能で提供するツールである。

- **COS オーケストレーター**: 全体またはプロジェクト単位の作業場所で依頼を整理し、作業エージェントへ委任し、返却を完了条件と照合して報告する。
- **COS Memory**: 許可されたプロジェクトの会話を秘匿化して二分木で保存し、`memory_*` MCP ツールと `learn`（知識化）で次のセッションへ受け渡す。

## 2. 配置とルール境界

### `~/.cos`（内部設定・DB）と `~/COS`（作業場所・ルール）の分離

| 場所 | 変数（既定） | 役割 | 置くもの |
| --- | --- | --- | --- |
| `~/.cos/` | `COS_HOME` | 設定・DB・内部データ専用 | `config.toml`、`memory.toml`、`cos.sqlite3`、`redact.key`、`lock`、`backups/`、`logs/`、`state/` |
| `~/COS/` | `COS_WORKSPACE` | 人間向けの作業場所とルール | 全体用 `AGENTS.md` / `AGENTS.cos.md`、`projects/<slug>/`、`tasks/`、任意の `local/` |

- `~/.cos/` にはプロジェクトフォルダ・`AGENTS.md`・`AGENTS.cos.md`・`tasks/`・`local/` を置かない。旧 `~/.cos-memory` / `AI_COMPANION_HOME` へのフォールバックは廃止する。

### プロジェクト作業場所の最小構成（増やさない方針）

- 案件作業場所は `~/COS/projects/<slug>/`（`<slug>` は小文字英数字と `._-`、作業場所直下は `git init` しない）とし、`AGENTS.md`（製品ルール）、任意の `AGENTS.cos.md`（案件固有の個別ルール）、`project.md`（登録名簿兼・薄い導線）、任意の `repos/`（関連リポジトリのクローン。主リポジトリ 1 つを `project.md` の `- ルート:` に登録）を置く。
- 役割が重複するファイル・フォルダ（`index.*`・`context/`・案件配下の `tasks/` 等）は増やさない。
  - 導線（副リポジトリ・進行中タスク・最新引き継ぎ・固有スキル一覧）は `project.md` に統合する。
  - タスク記録・引き継ぎは製品ルール `../../tasks/` に揃え、`~/COS/tasks/<slug>/<topic>-<YYYYMMDD>/`（全体横断は `~/COS/tasks/_global/`）へ置く。仕様はリポジトリ `docs/`、セッション横断の知見は COS Memory へ寄せる。
  - プロジェクト固有スキルは原則リポジトリ内（`<project_root>` 基準）に置き、`projects/<slug>/skills/` はコミットできない端末限定手順があるときだけ任意作成して `project.md` に発動条件を記す。
- 新規プロジェクト作成時は `~/.cos/memory.toml` の `[[projects]]`（`paths` に作業場所・リポジトリ・Orca ワークスペースを含める）へ登録し、`cos status` 確認後に初回 `cos start --project <slug>` で製品 `AGENTS.md` と記憶入口を配置する。`cos start` が自動生成する `.pi/`・`.claude/`・`.codex/`・`.mcp.json` は他案件へコピーしない。

### 製品ルール（`AGENTS.md`）と個別ルール（`AGENTS.cos.md`）の境界

- **製品ルール（`AGENTS.md`・編集不可・`cos` が配置）**: 仕組みと安全境界を定める（全体用とプロジェクト用の範囲分離、読込順、COS Memory の二分木と `memory_view` / `memory_logs` / `memory_search` / `memory_zoom` / `memory_origin` の利用規則、未確認事項の断定禁止、対象リポジトリの `AGENTS.md` / `CLAUDE.md`・既存変更の保護、同時編集の回避、不可逆操作の事前承認）。
- **個別ルール（`AGENTS.cos.md`・利用者が編集可）**: 共通は `~/COS/AGENTS.cos.md`、案件固有は `~/COS/projects/<slug>/AGENTS.cos.md` に集約する。`<project_root>/AGENTS.cos.md` は読込仕様上は対応するが、重複を避けるため原則使用しない。確認粒度・委任先エージェント/ツール・`repos/` の運用・担当範囲外確認などの進め方を定める。
- 優先順は「作業場所の固有 > リポジトリの固有 > 共通」。安全境界や対象プロジェクトのルールと競合する場合は実行を止めて利用者に確認する。

## 3. 設計原則

1. **機能を最小コアに絞る**: `cos` / `cos start`、`cos status`、`cos chat sync | view | mcp`、`cos learn`、`cos knowledge list | search | add | revoke`、`cos hook`、`cos schedule`、`cos backup` の 8 コア機能に集中し、それ以外の周辺機能・旧経路を残さない。
2. **一意仕様で分岐と確認を無くす**: ルール配置の置換/追記二択や退避・回復分岐、対話セットアップ、ホストや旧バージョンの互換分岐を持たず、単一の決定的な仕様で実装する。
3. **設定ファイル原本主義で生成コマンドを作らない**: `~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md` は原本ファイルを直接編集する（`cos setup`・`cos init`・`cos project`・`cos restart` 等は持たない）。DB と `redact.key` は Memory コマンド初回実行時に自動初期化する。
4. **テストも最小コアに絞る**: 単体テスト・Mock の自動 E2E・定量計測を 8 コアの仕様に合わせて維持し、廃止した分岐や互換経路のテストを残さない。
5. **一時方針（開発中）**: 承認済みの変更では後方互換性を気にせず、壊れた配置物や旧版設定は無理に修復せず新版で再配置して解決する。
6. **役割の重複を増やさない（最小ファイル・最小導線）**: 既存の役割（`project.md`・`~/COS/tasks/`・COS Memory・リポジトリ `docs/`）と重なるファイルやフォルダを増やさず、未使用コードや廃止済み設定・スキーマ名残も整理して保つ。

## 4. 外せない制約と開発運用

- 着手時に Git 差分を確認し、既存の変更・利用者データ・設定および導入先プロジェクトの `AGENTS.md` / `CLAUDE.md` を保護する（無断消去・上書き禁止、同一ファイルの同時編集禁止）。
- 秘匿化・project 分離・知識の保持（取り消しはオーナーの指示がある場合のみ）を維持する。
- モデル利用はサブスクリプション内に限定し、従量課金は行わず、日次上限（200,000 トークン）を維持する。
- Hermes は開発の道具または会話の入力元になり得るが、製品の実行時依存にしない。ソースコードやプロンプトのコピー・行単位の移植・機械的翻訳を禁止する。
- 外部公開・本番デプロイ・課金・データ消去・破壊的な Git 操作・`git push`・秘密情報の外部送信・本番 `~/.cos/`（DB・設定・`launchd` 定期実行）の変更・worktree やブランチの削除は、事前にユーザーの承認を得る。
- 開発セッションは Orca で管理する。変更を伴う作業や独立検証は原則 Orca 子ワークスペース（`worktree`）の Worker（用途別に `codex`・`claude`・`antigravity` を使い分け、並列時は分散・上限到達時は停止確定を確認して別系統へ切替）で進める。Antigravity セッションで `/swarm` を併用する場合、作業フォルダ配下にリポジトリがネストされている環境では個別 `git worktree` を割り当てて同時編集を避け、独立した検証役（`verifier`）の審査を経て統合する。
- 検証は `./check.sh` を基本とし、未実施の検証は必ず明記する。開発中の実データ検証では時刻（定期実行・日次上限の戻り）を待たず、本番 `~/.cos/` を `mktemp -d`（`0700`）へ複製して小さく実行し、検証後に一時ディレクトリを削除して本番無変更を確認する。本番の `cos schedule` は確認済み経路のみに使う。
- 説明・返答は固定の 4 見出しテンプレを課さず、結論から簡潔に述べ、必要に応じて前提・具体例・初出用語の補足を添える。

## 5. 仕様の正本（現行5文書）

仕様の優先順・参照先は以下の 5 文書とする（推奨案・未検証事項を確定仕様として扱わない）。

1. `docs/requirements.md` — 製品全体の要件（目的・8つのコア機能・制約）
2. `docs/orchestrator/cos-command-requirements.md` — `cos` コマンドの要件
3. `docs/orchestrator/cos-command-basic-design.md` — `cos` コマンド・オーケストレーターの基本設計
4. `docs/memory/requirements-v1.3.md` — COS Memory の要件定義書（`docs/memory/design-rationale-v1.3.md` は設計根拠の参考記録）
5. `docs/memory/basic-design-v1.0.md` — COS Memory の基本設計書

導入方法・設定ファイルの原本例・日々の利用手順は `docs/orchestrator/cos-orchestrator-setup.md` を参照する。
