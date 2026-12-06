# COS コマンド 要件

> **位置づけ**：公開 `cos` コマンドの要件定義（8 コア機能・設定ファイル原本主義の単一仕様）

## 目的

**最小の 8 コア機能でオーケストレーター起動・状態確認・Memory 運用を行う**

## 制約

- 保存済み DB・会話・知識の出所と利用者の設定（`~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/AGENTS.cos.md` 等）の保護
- 対象プロジェクトの開発ルール（`<project_root>/AGENTS.md`・`CLAUDE.md`）の無断変更禁止
- 対話ウィザード・生成コマンド・互換フォールバックを持たず、設定ファイル原本を正とする
- ルール配置は単一仕様とし、置換/追記の二択や確認・退避・回復分岐を設けない
- エージェントの外で行う決まった処理だけをコマンドに配置し、依頼・委任・返却の照合はルールとスキルで実施する

## コアコマンド（8機能）

1. **`cos` / `cos start`**：全体用（`~/COS/`）またはプロジェクト用（`~/COS/projects/<slug>/`）のオーケストレーターを、いまのターミナルで起動する。作業場所に単一仕様の製品 `AGENTS.md` を配置し、既定の `~/COS/AGENTS.cos.md` が無ければ作成する（既存個別ルールは上書きしない）。起動先の選択は持たず、Orca・herdr などのタブ・ペインの中で実行する。起動できるエージェントは pi・codex・claude の 3 種で、Hermes・Antigravity（委任先専用）を指定すると終了コード 2 で止める。同じ範囲（全体または同じプロジェクト）の二重起動は OS 排他ロックで配置・記録の前に拒否し、終了コード 3 で止める（別の範囲は並行して起動できる）。`cos start` を経ずに再開した既存セッションは `--attach --pid <pid>` と明示の `--global`／`--project <slug>` で後付け登録でき（macOS のみ）、同じロックで `cos start` と相互に排他する。登録はそのプロセスの終了で終わり（再生成されたセッションは再登録が必要）、`--release` で解除する。見張りが止まっても対象が生存または確認不能なら拒否を続ける。範囲の作業場所で動く未登録のエージェント（macOS で検出）がいれば `cos start`・`--attach` は終了コード 3 で止め、登録コマンド（`cos start --attach --pid <pid> …`）を示す。登録は Memory の設定・承認と独立し、何も配置しない
2. **`cos status`**：`~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md`、前回の `cos start`（および登録）の記録と稼働中（ロック保持中・登録中）の範囲、見張りが止まった登録の要確認、launchd スケジュール、不足項目を読み取り専用で表示する
3. **`cos chat sync | view | mcp`**：許可プロジェクトの会話取り込み、二分木 view の表示、stdio MCP サーバーの提供
4. **`cos learn`**：会話木から学習してプロジェクト知識を公開する（日次 200,000 トークン上限）
5. **`cos knowledge list | search | add | revoke`**：公開済み知識の一覧・検索・手動追加・理由付き取り消し
6. **`cos hook`**：会話入口と MCP 用の最小フックの導入・状態確認・削除
7. **`cos schedule`**：macOS launchd による毎日の DB バックアップ + `chat sync` + `learn` の登録・状態確認・解除
8. **`cos backup`**：SQLite DB の安全なバックアップ作成

## 対象外（削除・非サポート）

- `cos setup`・`cos init`・`cos restart`・`cos project`（原本ファイルを直接編集し、`cos status` で確認する）
- ルール配置の置換/追記選択（`--rules-choice`、`AGENTS.bak.md`、回復領域）
- 起動先の選択（`--host`・設定の `host`）と Orca の制御（`orca agent launch`・タブ名付け・Orca タブ単位の二重起動判定・`[orca] stale_tab`・`--worktree`・`--new`）。設定に `host` や `[orca]` が残っていれば設定誤り（終了コード 2）とし、消すべきキーを示す
- `herdr`・`background` ホスト
- 廃止済みコマンド・旧機能：`delegate`・`collect`・`verify`・`launch`・`hint`・Task Workspace・`.aidd` 読取・`cos ct`・旧 v1（`discover`/`ingest`/`run`/`triage`/`replay`/`skills setup`/`start codex`/`migration_v2`/`~/.cos-memory` フォールバック）・`judge-reject`・`knowledge rollback/history`・`hook context`

## 関連資料

- 製品全体：[要件の概要](../requirements.md)
- コマンド基本設計：[COS コマンド基本設計](cos-command-basic-design.md)
- 設定例と利用手順：[セットアップ](cos-orchestrator-setup.md)
- Memory の詳細要件：[Memory 要件定義書](../memory/requirements-v1.3.md)
