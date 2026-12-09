# Chief of Staff 製品要件の概要

> **位置づけ**：製品全体の目標要件の正本（10 コア機能・`~/.cos` と `~/COS` の分離・単一仕様に準拠）

## 利用目的

**会話で得た知識の再利用と 全体またはプロジェクトごとのオーケストレーターから AI エージェントへの作業依頼**

## 10 のコア機能

1. **`cos` / `cos start`**：全体用（`~/COS/`）またはプロジェクト用（`~/COS/projects/<slug>/`）のオーケストレーターを、ルールと記憶入口（hook・MCP）を配置したうえで、いまのターミナルで起動する
2. **`cos status`**：設定・登録済みプロジェクト・セッション・定期実行・不足項目を読み取り専用で一覧表示する
3. **`cos chat sync | view | mcp`**：許可プロジェクトの会話ログを取り込み、二分木で秘匿化保存し、view 表示と stdio MCP サーバーを提供する
4. **`cos learn`**：会話木から事実・判断・手順を学習し、プロジェクト知識を自動公開する（日次 200,000 トークン上限）
5. **`cos knowledge list | search | add | revoke`**：公開済み知識の一覧・検索・手動追加・本人指示による理由付き取り消しを行う
6. **`cos hook`**：`claude`・`codex`・`pi` の通常セッション（Orca Worker を含む）向けに会話入口フックと `cos-memory` MCP 設定の導入・状態確認・解除を行う（global 指定時は `cwd` 解決の project scope・未一致時 fail-closed で配置し、`cos start` 作業場所入口との重複注入を抑止する。個人設定の変更は明示的な `cos hook install | uninstall` 実行時に限る。Antigravity は現在 `cos hook` 未実装であり禁止ではない）
7. **`cos schedule`**：macOS launchd による毎日の DB バックアップ + `chat sync` + `learn` を登録・確認・解除する
8. **`cos backup`**：SQLite DB の安全なバックアップを作成する
9. **`cos project new | list | show`**：プロジェクト用作業場所（`project.md`・個別ルールの雛形・製品ルールのリンク・`repos/`・`tasks/`）を無いときだけ作り、登録内容とオーケストレーターの稼働・タスク件数を読み取る（`memory.toml` への追記は `--memory` を明示したときだけ）
10. **`cos task new | list | show | start | resume | update | done | clean`**：タスクの記録（`task.json`）と `tasks/<task>/worktrees/<repo>/` の git worktree を作り、タスクのセッションをいまのターミナルで起動・記録し、状態と進捗を記録する。削除を伴うのは承認後の `cos task clean --yes` だけ

Phase 1 で `cos project new | list | show`・`cos task new | list | show`・`cos task start --role lead`・`cos task new --no-worktree` を実装済み。`cos task resume | update | done | clean` と `lead` 以外の役割は Phase 2・3 で実装する。コマンドごとの動作・JSON 契約・`task.json`・終了コード・ロックは [`cos project`・`cos task` 基本設計](orchestrator/cos-project-task-design.md) を正とする

## 配置とルール境界

### ディレクトリ分離

- **`~/.cos/`（`COS_HOME`）**：設定・DB・内部データ（`config.toml`、`memory.toml`、`cos.sqlite3`、`redact.key`、`lock`、`backups/`、`logs/`、`state/`）と、製品ルールの原本（`AGENTS.global.md`・`AGENTS.project.md`・`AGENTS.common.md`）。プロジェクトフォルダ・`tasks/`・利用者の個別ルール（`AGENTS.md`）は置かない。旧 `~/.cos-memory` / `AI_COMPANION_HOME` フォールバックは廃止する
- **`~/COS/`（`COS_WORKSPACE`）**：人間向けのオーケストレーター作業場所とルール
  - 全体用作業場所：`~/COS/`（`AGENTS.md` 個別ルール、`AGENTS.global.md` 製品ルールへのリンク）
  - プロジェクト用作業場所：`~/COS/projects/<slug>/`（`AGENTS.md` 個別ルール、`AGENTS.project.md`・`AGENTS.common.md` 製品ルールへのリンク、`project.md` プロジェクト登録/概要、任意の利用者管理 `repos/`、タスク記録と worktree の `tasks/<task>/`）
  - 全体用タスク：`~/COS/tasks/<task>/`（worktree は作らない）

### ルール境界

- **製品ルール（`AGENTS.global.md`・`AGENTS.project.md`・`AGENTS.common.md`・編集不可）**：原本を `~/.cos` に置き、各作業場所へ同名でシンボリックリンクを張る。書くのは COS の機能とルールの読み込みに関することだけ（個別ルールを読むこと、COS Memory の読み込み方法、`cos` コマンドの参照先）
- **個別ルール（`AGENTS.md`・利用者が作成・編集）**：各作業場所に置く利用者のルール。確認粒度・返答形式・委任先エージェント/ツール・`repos/` 運用・担当範囲外確認などの進め方や、プロジェクトの構成を定める。無ければ雛形が置かれ、製品ルールへの参照行が自動で追加される。`cos` は利用者の内容を上書きしない
- 製品ルール・コード・仕様は中立を保ち、特定のエージェントやツールの用途を制限・禁止するルールや特定ワークフローへの強制を持ち込まない。未実装の連携は「禁止」ではなく「未対応（手動設定または将来の対応対象）」として扱う
- 作業場所の製品ルールは常にリンクとし、コピーを置かない。`cos start` は起動した範囲に関係なく全体用と登録済み全プロジェクトの製品ルールをリンクに張り直し（原本と内容の異なる実ファイルは `<名前>.bak` に控える）、`cos status` はリンクでない・リンク切れ・別の場所を指す・原本なしを不足項目として示す
- 旧方式（`AGENTS.md` が製品ルールのコピー、個別ルールは `AGENTS.cos.md`）からの移行はコマンド側では行わず、移行スキル `cos-rules-migration`（`skills/cos-rules-migration/SKILL.md`）の手順に従う

### 設定ファイル原本主義

- `~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md` は利用者が原本を直接編集する（対話の生成・登録ウィザードは持たない）
- `project.md` と作業場所は `cos project new` が無いときだけ作り、既存の `project.md` は上書きしない（手で作ってもよい）
- `memory.toml` は `cos project new --memory` を明示したときだけ `[[projects]]` を追記し（同じ `id` があれば何もしない）、書く前に `~/.cos/backups/` へ控える。`config.toml` を書き換えるコマンドは持たない
- DB（`cos.sqlite3`）と `redact.key` は Memory コマンドの初回実行時に欠落していれば自動初期化する

## 共通制約

- 保存済み DB・会話・知識とその由来および利用者の設定・個別ルールの無断消去・上書き禁止
- 対象プロジェクト自身の開発ルールの尊重とルートの `AGENTS.md`・`CLAUDE.md` の無断書き換え禁止
- 既存の秘匿化・project 分離・知識の保持（取り消しはオーナーの指示がある場合のみ）を維持
- モデル利用はサブスクリプション内に限定 従量課金なし 学習・要約の日次上限（各 200,000 トークン）を維持
- Hermes は会話の入力元や利用エージェントになり得るが製品の実行時依存にはしない Hermes のコードやプロンプトのコピー・行単位の移植・機械的翻訳は禁止
- 外部公開・本番デプロイ・課金・データ消去・破壊的 Git 操作・秘密情報の外部送信は事前に利用者の承認を得る
- 同時競合の全ケースの保護・自動復旧・エージェント自身による品質評価は要件外

## 機能別の要件

### 会話の取り込みと参照

- 管理役を経由しない会話も対象とし 許可されたプロジェクト（`memory.toml` の `[[projects]]`）の会話を取り込む
- 二分木による会話表現と `memory_view` / `memory_logs` / `memory_search` / `memory_zoom` / `memory_origin` / `memory_date` による出所追跡・参照
- 全体用（full scope）とプロジェクト用（project scope）の範囲分離

### 学習と知識の利用

- 会話木から事実・判断・再利用できる手順を整理してプロジェクト知識を自動公開 学習不要なら知識を作らず終了
- 公開済み知識は既定で保持 取り消しは本人の指示により理由付きで実施し以後の利用・再提案を抑制
- 手動実行（`cos learn`）または毎朝1回の自動実行（`cos schedule`）と日次上限到達時の停止

### オーケストレーターと依頼

- 全体用とプロジェクト用の選択・起動とプロジェクト用の対象範囲（登録ルート・worktree・任意の `repos/`）の明示
- 依頼を整理して担当へ受け渡し 返却・未確認事項を照合して報告（整理の形式は個別ルールで選ぶ。例：Goal・Context・Constraints・Done when の4要素）
- タスクの作成・worktree・起動・状態と進捗の記録は決まった処理として `cos task` が行う
- 委任の判断・返却の照合の手順はルールとスキルで実施し `cos` の専用コマンドには持たない
- ホストに依存する委任の手順とモデルの選び方はホスト側の連携層（Herdr App では cos-herdr-app の `herdr-cos` と `routing.toml`）に置く

## 対象範囲と現状

- 対応エージェント：Claude Code・Codex・Pi・Antigravity（`cos start` の起動先はこの 4 種。Antigravity は学習実行役には使わない）　Hermes は会話の入力元（`cos chat sync` の取込）としてだけ扱い、`cos start` の起動先・学習実行役には使わない
- 起動先：`cos start`・`cos task start` を実行したターミナルのみ。`cos` のコアは Orca・Herdr App などのホストを制御せず、問い合わせもしない。Herdr App のスペース・タブ・ペインの作成と命名は cos-herdr-app の連携層 `herdr-cos` が行い、その中で `cos` を起動する。Orca などでは利用者がタブ・ペインを開いてその中で実行する
- 同じ範囲（全体・各プロジェクト）の `cos start` は同時に 1 つだけ：OS の排他ロック（`~/.cos/state/locks/`）で二重起動を配置・記録の前に拒否する（終了コード 3）
- 同じタスクのリード（`cos task start --role lead`）は同時に 1 つだけ：タスクごとのロックで記録の前に拒否する（終了コード 3）。リード以外の役割にロックはない
- 対象外として整理した旧機能：`cos setup`・`cos init`・`cos restart`・ルール配置の二択/退避/回復・起動先の選択（`--host`・設定の `host`）・Orca 起動（タブ名付け・Orca タブ単位の二重起動判定・`[orca] stale_tab`）・`herdr` / `background` ホスト（`cos start` の起動先としての旧ホスト。Herdr App の画面操作は cos-herdr-app の連携層が受け持つ）・旧 `delegate`/`collect`/`verify`/`launch`/`hint`・Task Workspace（旧機能。現行の `cos task` とは別物）・`.aidd` 読取・`cos ct`・旧 v1 経路（`discover`/`ingest`/`run`/`triage`/`replay`/`skills setup`/`start codex`/`migration_v2`/`~/.cos-memory` フォールバック）・`judge-reject`・`knowledge rollback/history`・`hook context`
- 未検証事項：現行配置での実エージェントによるルール読込・実ログ取込・実環境 MCP/hook/launchd 動作は実機検証が必要

## 詳細の正本

- Memory の要件：[Memory 要件定義書](memory/requirements-v1.3.md)
- Memory の基本設計：[Memory 基本設計書](memory/basic-design-v1.0.md)
- コマンドと起動の要件：[COS コマンド要件](orchestrator/cos-command-requirements.md)
- コマンドとオーケストレーターの基本設計：[COS コマンド基本設計](orchestrator/cos-command-basic-design.md)
- プロジェクト・タスクの基本設計と JSON 契約：[`cos project`・`cos task` 基本設計](orchestrator/cos-project-task-design.md)
- セットアップ・設定ファイルの原本例・利用手順：[セットアップ](orchestrator/cos-orchestrator-setup.md)


## 会話の明示登録

既存の会話は `cos start --attach --source <名前空間> --session-id <会話ID> --global|--project <slug>` で明示登録し、同じ範囲・名前空間・ID を指定した `--release` で明示解除する。登録はプロセス終了を越えて保持され、同じ範囲の起動と登録を拒否する。`cos status` は明示解除の必要性と破損を表示する。ロックのもとで登録の形式・チェックサム・権限を検査し、破損は自動解除しない。会話 ID は利用者の宣言で本人認証ではなく、同一 OS ユーザーの意図的な偽装や記録の完全削除は防げない。登録・解除は macOS で利用でき、他 OS でも既存登録を無視して起動しない。登録は Memory 設定・承認・DB と独立する。Orca の会話 ID は `ORCA_AGENT_SESSION_ID` や Orca のセッション ID 表示で確認でき、同じ会話の2ターンで一致したが、再起動後の安定性は未検証。
