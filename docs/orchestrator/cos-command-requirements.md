# COS コマンド 要件

> **位置づけ**：公開 `cos` コマンドの要件定義（8 コア機能・設定ファイル原本主義の単一仕様）

## 目的

**最小の 8 コア機能でオーケストレーター起動・状態確認・Memory 運用を行う**

## 制約

- 保存済み DB・会話・知識の出所と利用者の設定（`~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/AGENTS.cos.md` 等）の保護
- 対象プロジェクトの開発ルール（`<project_root>/AGENTS.md`・`CLAUDE.md`）の無断変更禁止
- 対話ウィザード・生成コマンド・互換フォールバックを持たず、設定ファイル原本を正とする
- ルール配置は単一仕様とし、置換/追記の二択や確認・退避・回復分岐を設けない
- 個別ルール `AGENTS.cos.md` は利用者が作業場所（`~/COS/AGENTS.cos.md`、`~/COS/projects/<slug>/AGENTS.cos.md`）に任意で置くユーザーカスタムファイルとし、優先順は「プロジェクト固有 > 共通」の 2 層。`cos` は自動生成・上書き・Git 管理しない
- 製品は中立を保ち、特定のエージェントやツールの用途制限・禁止や特定ワークフローの強制を持ち込まない。未実装の連携は「未対応」として扱い「禁止」にしない
- エージェントの外で行う決まった処理だけをコマンドに配置し、依頼・委任・返却の照合はルールとスキルで実施する

## コアコマンド（8機能）

1. **`cos` / `cos start`**：全体用（`~/COS/`）またはプロジェクト用（`~/COS/projects/<slug>/`）のオーケストレーターを、いまのターミナルで起動する。作業場所に単一仕様の製品 `AGENTS.md` だけを配置する（利用者の個別ルール `AGENTS.cos.md` は作成・上書きせず、あれば読む）。起動先の選択は持たず、Orca・herdr などのタブ・ペインの中で実行する。起動できるエージェントは pi・codex・claude・antigravity の 4 種で、Hermes を指定すると終了コード 2 で止める。同じ範囲（全体または同じプロジェクト）の二重起動は OS 排他ロックで配置・記録の前に拒否し、終了コード 3 で止める（別の範囲は並行して起動できる）
2. **`cos status`**：`~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md`、前回の `cos start` の記録と稼働中（ロック保持中）の範囲、launchd スケジュール、不足項目を読み取り専用で表示する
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


## 会話の明示登録

既存の会話は `cos start --attach --source <名前空間> --session-id <会話ID> --global|--project <slug>` で明示登録し、同じ範囲・名前空間・ID を指定した `--release` で明示解除する。登録はプロセス終了を越えて保持され、同じ範囲の起動と登録を拒否する。`cos status` は明示解除の必要性と破損を表示する。ロックのもとで登録の形式・チェックサム・権限を検査し、破損は自動解除しない。会話 ID は利用者の宣言で本人認証ではなく、同一 OS ユーザーの意図的な偽装や記録の完全削除は防げない。登録・解除は macOS で利用でき、他 OS でも既存登録を無視して起動しない。登録は Memory 設定・承認・DB と独立する。Orca の会話 ID は `ORCA_AGENT_SESSION_ID` や Orca のセッション ID 表示で確認でき、同じ会話の2ターンで一致したが、再起動後の安定性は未検証。
