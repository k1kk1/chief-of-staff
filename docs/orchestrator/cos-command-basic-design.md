# COS コマンドとオーケストレーター 基本設計

> **位置づけ**：`cos` コマンドとオーケストレーターの目標基本設計（Stage 2/3 で現行コードの整理を順次実施する。実装の差分は末尾に記す）

**`cos` を入口に 8 つのコア機能で全体またはプロジェクトの作業場所を開き 作業依頼と会話の知識を利用する**

- 要件の正本：[製品要件](../requirements.md)・[COS コマンド要件](cos-command-requirements.md)
- 設定例と手順：[セットアップと利用](cos-orchestrator-setup.md)

## 構成と責務

| 構成 | 責務 |
| --- | --- |
| `cos`・`src/cos_command/` | 8 コアコマンドの引数振り分け・起動・状態確認・Memory 呼び出し |
| `src/cos_orchestrator/` | スコープ解決・単一仕様のルール配置・起動文脈・状態の組み立て |
| 製品ルール・個別ルール・スキル | 依頼の整理（4要素）・作業担当への受け渡し・返却の照合 |
| COS Memory (`src/cos_memory/`) | 会話の取込・秘匿化・二分木と view・MCP・学習と知識管理・hook/schedule/backup |
| 起動先 | Orca・端末（`here`）でのエージェント起動 |

- コードの役割：設定読込・スコープ解決・単一仕様のルール配置・起動・DB 管理などの決定的処理
- ルールの役割：エージェントによる判断と行動の指示（ルールの記述自体はコードによる強制ではない）
- 対応エージェント：Claude Code・Codex・Pi・Hermes（Hermes は会話入力元または起動エージェントであり学習実行役には使わない）

## ディレクトリ分離：`~/.cos/` と `~/COS/`

| 区分 | パス（環境変数・既定） | 用途・配置物 |
| --- | --- | --- |
| 内部設定・DB | `COS_HOME`（既定 `~/.cos/`） | `config.toml`・`memory.toml`・`cos.sqlite3`・`redact.key`・`lock`・`backups/`・`logs/`・`state/` |
| 人間向け作業場所 | `COS_WORKSPACE`（既定 `~/COS/`） | 全体用（`AGENTS.md`・`AGENTS.cos.md`）、`projects/<slug>/`、`tasks/`、任意の `local/` |

- `~/.cos/` にはプロジェクトフォルダ・`AGENTS.md`・`AGENTS.cos.md`・`tasks/`・`local/` を置かない。旧 `~/.cos-memory` と `AI_COMPANION_HOME` フォールバックは使用しない。
- `~/COS/projects/<slug>/` にはプロジェクト用 `AGENTS.md`、任意のプロジェクト固有 `AGENTS.cos.md`、`project.md`（プロジェクト登録・概要）、任意の利用者管理 `repos/` を置く。

## ルール境界と単一仕様配置

| 場所 | 区分 | 管理 | 役割 |
| --- | --- | --- | --- |
| `~/COS/AGENTS.md` | 製品ルール | `cos` が配置（編集不可） | 全体用の仕組み・安全境界・Memory 規則・読込順 |
| `~/COS/projects/<slug>/AGENTS.md` | 製品ルール | `cos` が配置（編集不可） | プロジェクト用の仕組み・安全境界・Memory 規則・読込順 |
| `~/COS/AGENTS.cos.md` | 個別ルール（共通） | 利用者が編集 | 確認粒度・返答形式・委任先・`repos/` 運用等の作業スタイル |
| `~/COS/projects/<slug>/AGENTS.cos.md` | 個別ルール（固有・任意） | 利用者が編集 | 特定プロジェクト向けの作業スタイル（共通より優先） |
| `<project_root>/AGENTS.cos.md` | 個別ルール（固有・任意） | 利用者が編集 | リポジトリ側に置く任意のプロジェクト用作業スタイル |
| `<project_root>/AGENTS.md`・`CLAUDE.md` | 対象ルール | 対象プロジェクト所有 | 対象の開発ルール（`cos` は作成・改変・上書きしない） |

- **単一仕様の配置**：`cos` / `cos start` は対象作業場所（`~/COS/` または `~/COS/projects/<slug>/`）に製品ルール `AGENTS.md` を配置する。置換/追記の二択（`--rules-choice`）・対話確認・`AGENTS.bak.md`・回復領域分岐は持たない。
- `~/COS/AGENTS.cos.md` は未存在時のみ雛形を置き、既存の個別ルールは絶対に上書きしない。プロジェクト固有の `AGENTS.cos.md` は利用者が任意に作成する。
- 個別ルールが安全境界（製品ルール）や対象プロジェクトのルールと両立しない場合は、実行を止めて利用者に確認する。

## 設定ファイル原本主義とプロジェクト登録

- **`~/.cos/config.toml`**：端末ごとの起動エージェント・モデル・effort・機能別 LLM・Orca タブ付け替え（`[orca] stale_tab`）・Memory 入口設定。
- **`~/.cos/memory.toml`**：タイムゾーン・取込ソース・許可プロジェクト（`[[projects]]`）・学習の日次上限（`daily_token_budget = 200000`）。
- **`~/COS/projects/<slug>/project.md`**：オーケストレーターが認識するプロジェクト登録・対象ルート（`- ルート: ~/...` または絶対パス）・概要。
- これらは利用者が原本例を参考に直接編集する（`cos setup`・`cos init`・`cos project` による生成や自動書き換えは行わない）。
- SQLite DB（`~/.cos/cos.sqlite3`）と秘密情報マスキング鍵（`~/.cos/redact.key`）は Memory コマンド初回実行時に自動初期化する。

## 8つのコア機能の動作

1. **`cos` / `cos start`**：
   - `--global`・`--project <slug>`・カレントディレクトリ（登録済み `project.md` のルート/worktree または `~/COS/projects/<slug>/` に一致すればそのプロジェクト、それ以外は全体用）でスコープを決定する。未登録フォルダの自動登録や未設定時の対話 setup は行わない。
   - Orca または `--host here`（端末）で起動する。Orca で同名タブが開いている場合は既存セッションを案内する（`--new` 指定時は `[orca] stale_tab` に従って古いタブをリネームして新規起動）。
   - `--print` は起動や配置を行わず起動指示の内容のみ表示する。
2. **`cos status`**：
   - `~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md`、Orca セッション状態、launchd スケジュール、不足項目を読み取り専用で表示する。
3. **`cos chat sync | view | mcp`**：
   - `memory.toml` の許可プロジェクトに属するセッションログを同期し、二分木と秘匿化本文を `~/.cos/cos.sqlite3` に保存する。`view` で予算内表示、`mcp` で stdio MCP サーバー（`memory_view`・`memory_zoom`・`memory_date`・`memory_logs`・`memory_search`・`memory_origin`）を提供する。
4. **`cos learn`**：
   - 会話木の枝から学習し、プロジェクト知識を自動公開する（日次 200,000 トークン上限、legacy digest フォールバックなし）。
5. **`cos knowledge list | search | add | revoke`**：
   - 公開済み知識の一覧・検索・手動追加・オーナー指示による理由付き取り消しを提供する。
6. **`cos hook`**：
   - エージェントの会話入口および MCP 設定の最小フックを導入・確認・削除する。
7. **`cos schedule`**：
   - macOS launchd に日次ジョブ（`backup` → `chat sync` → `learn`）を登録・確認・解除する。
8. **`cos backup`**：
   - `~/.cos/cos.sqlite3` の安全なオンラインバックアップを `~/.cos/backups/` に作成する。

## Stage 2/3 への整理方針と現行との差

- 本書および関連仕様書はオーナー承認済みの目標仕様（8 コア機能・`~/.cos` と `~/COS` の分離・設定ファイル原本主義）を正本として記述している。
- 現行コードベースには Stage 2/3 で整理予定の旧経路（`cos setup`・`cos init`・`cos restart`・`cos project`・`rule_placement` 二択分岐・`herdr`/`background` ホスト・旧 Task Workspace / `.aidd` 読取・`cos ct`・旧 v1 経路）が段階的に残存しており、Stage 2・Stage 3 の作業で順次削除・統合する。
- 現行配置での実エージェント（Claude Code・Codex・Pi・Hermes）のルール読込順、実ログ取込、実環境での MCP/hook/launchd 動作は実機検証が必要であり、未検証事項を実装確認済みとして扱わない。
