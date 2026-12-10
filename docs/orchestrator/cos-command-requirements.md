# COS コマンド 要件

> **位置づけ**：公開 `cos` コマンドの要件定義（10 コア機能・設定ファイル原本主義の単一仕様）

## 目的

**最小の 10 コア機能でオーケストレーター起動・状態確認・プロジェクトとタスクの記録・Memory 運用を行う**

## 制約

- 保存済み DB・会話・知識の出所と利用者の設定（`~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/AGENTS.md` 等）の保護
- 対象プロジェクトの開発ルール（`<project_root>/AGENTS.md`・`CLAUDE.md`）の無断変更禁止
- 対話ウィザード・互換フォールバックを持たず、設定ファイル原本を正とする
- 生成コマンドの例外は `cos project new`（作業場所と `project.md` を無いときだけ作り、既存は上書きしない。`memory.toml` への追記は `--memory` 明示時だけ）と `cos task new`（タスク記録と worktree）の 2 つに限る。`config.toml` を生成・書き換えるコマンドは持たない
- ルール配置は単一仕様とし、置換/追記の二択や確認・退避・回復分岐を設けない
- 個別ルール `AGENTS.md` は各作業場所に置く利用者のルール。無ければ雛形が置かれ、製品ルールへの参照行が自動で追加される。`cos` は利用者の内容を上書き・Git 管理しない
- 製品は中立を保ち、特定のエージェントやツールの用途制限・禁止や特定ワークフローの強制を持ち込まない。未実装の連携は「未対応」として扱い「禁止」にしない
- エージェントの外で行う決まった処理だけをコマンドに配置し、依頼・委任・返却の照合はルールとスキルで実施する。タスクの記録・worktree の作成と片付け・タスクのセッションの起動とロック・状態と進捗の記録は決まった処理としてコマンドに置く
- コアはホスト（Orca・Herdr App など）を制御・問い合わせしない。ホストの画面操作は連携層が `--json` の契約だけを使って行う

## コアコマンド（10機能）

1. **`cos` / `cos start`**：全体用（`~/COS/`）またはプロジェクト用（`~/COS/projects/<slug>/`）のオーケストレーターを、いまのターミナルで起動する。作業場所に製品ルール（`~/.cos` の原本へのシンボリックリンク）を配置する（個別ルール `AGENTS.md` は無ければ雛形を作成し、内容は上書きしない）。製品ルールのリンクは起動した範囲に関係なく全体用と登録済み全プロジェクトについて確認し、コピー・リンク切れ・別の場所を指すリンクを張り直す（原本と内容の異なる実ファイルは `<名前>.bak` に控える）。起動先の選択は持たず、Orca・herdr などのタブ・ペインの中で実行する。起動できるエージェントは pi・codex・claude・antigravity の 4 種で、Hermes を指定すると終了コード 2 で止める。同じ範囲（全体または同じプロジェクト）の二重起動は OS 排他ロックで配置・記録の前に拒否し、終了コード 3 で止める（別の範囲は並行して起動できる）。`--resume` は同じ範囲の直前の会話を続け、続けられなければ警告して新しい会話で起動する
2. **`cos status`**：`~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md`、前回の `cos start` の記録と稼働中（ロック保持中）の範囲、launchd スケジュール、不足項目（全体用と各登録プロジェクトの製品ルールがリンクでない・リンク切れ・別の場所を指す・原本が無い場合を含む）を読み取り専用で表示する
3. **`cos chat sync | view | mcp`**：許可プロジェクトの会話取り込み、二分木 view の表示、stdio MCP サーバーの提供
4. **`cos learn`**：会話木から学習してプロジェクト知識を公開する（日次 200,000 トークン上限）
5. **`cos knowledge list | search | add | revoke`**：公開済み知識の一覧・検索・手動追加・理由付き取り消し
6. **`cos hook`**：会話入口と MCP 用の最小フックの導入・状態確認・削除
7. **`cos schedule`**：macOS launchd による毎日の DB バックアップ + `chat sync` + `learn` の登録・状態確認・解除
8. **`cos backup`**：SQLite DB の安全なバックアップ作成
9. **`cos project new | list | show`**：プロジェクト用作業場所（`project.md`・個別ルールの雛形・製品ルールのリンク・`repos/`・`tasks/`）の作成と、登録内容・オーケストレーターの稼働・`memory.toml` 登録の有無・タスク件数の読み取り。`new` は同じ内容の再実行で何も変えず、既存の `project.md` とルートが異なれば終了コード 4 で止める
10. **`cos task new | list | show | start | resume | update | done | clean`**：タスク記録（`task.json`）と `tasks/<task>/worktrees/<repo>/` の git worktree（元は作業場所の `repos/` 直下だけ・ブランチ `task/<task>`）の作成、タスクのセッションのいまのターミナルでの起動と記録、状態と進捗の記録、承認後の worktree の片付け。同じタスクのリードの二重起動はロックで拒否して終了コード 3。全体用タスク（`--global`）は worktree を作らない

共通の要件（`cos project`・`cos task`）

- すべてのサブコマンドが `--json` を持ち、stdout に 1 つの JSON オブジェクトを出す（失敗時も `cos.error/1` で同じ形）。`schema` の数字は互換性を壊す変更でだけ上げる
- 終了コード：0 成功・1 実行時の失敗・2 引数や設定の誤り・3 ロック使用中・4 既存の状態との競合
- 書き込みは一時ファイルからの `rename` とし、`task.json` はタスク単位のメタデータロックのもとで更新する
- 削除を伴うのは `cos task clean --yes` だけで、既定は計画の表示だけ。未コミット変更・未マージのコミット・稼働中のセッションがあれば何も消さずに終了コード 4。未マージのブランチは消さない
- 旧タスク（`task.json` のないフォルダ）は移行せず `legacy` として表示だけする
- 完了・片付け後のタスクは `cos task resume` だけが `active` に戻す。片付け後は同じ場所に worktree を作り直し、作り直せなければ何も変えない。`--new` を付けると会話を引き継がずに再開する
- 記録を閉じずに終わったセッションは中断として示し、タスクの状態は変えない
- 報告はセッションと回数ごとに別のファイルに残し、上書きさせない
- 動作・JSON 契約・`task.json`・ロックの詳細は [`cos project`・`cos task` 基本設計](cos-project-task-design.md) を正とする

## 対象外（削除・非サポート）

- `cos setup`・`cos init`・`cos restart`（原本ファイルを直接編集し、`cos status` で確認する）
- ルール配置の置換/追記選択（`--rules-choice`、`AGENTS.bak.md`、回復領域）
- 起動先の選択（`--host`・設定の `host`）と Orca の制御（`orca agent launch`・タブ名付け・Orca タブ単位の二重起動判定・`[orca] stale_tab`・`--worktree`・`--new`）。設定に `host` や `[orca]` が残っていれば設定誤り（終了コード 2）とし、消すべきキーを示す。`cos start --worktree` は対象外のままで、`cos task new` による worktree の作成とは別物
- `herdr`・`background` ホスト（`cos start` の起動先としての旧ホスト）。Herdr App のスペース・タブ・ペインの操作はコアに置かず、cos-herdr-app の連携層 `herdr-cos` が受け持つ
- 廃止済みコマンド・旧機能：`delegate`・`collect`・`verify`・`launch`・`hint`・Task Workspace（旧機能。現行の `cos task` とは別物）・`.aidd` 読取・`cos ct`・旧 v1（`discover`/`ingest`/`run`/`triage`/`replay`/`skills setup`/`start codex`/`migration_v2`/`~/.cos-memory` フォールバック）・`judge-reject`・`knowledge rollback/history`・`hook context`

## 関連資料

- 製品全体：[要件の概要](../requirements.md)
- コマンド基本設計：[COS コマンド基本設計](cos-command-basic-design.md)
- プロジェクト・タスクの基本設計と JSON 契約：[`cos project`・`cos task` 基本設計](cos-project-task-design.md)
- 設定例と利用手順：[セットアップ](cos-orchestrator-setup.md)
- Memory の詳細要件：[Memory 要件定義書](../memory/requirements-v1.3.md)


## 会話の明示登録

既存の会話は `cos start --attach --source <名前空間> --session-id <会話ID> --global|--project <slug>` で明示登録し、同じ範囲・名前空間・ID を指定した `--release` で明示解除する。登録はプロセス終了を越えて保持され、同じ範囲の起動と登録を拒否する。`cos status` は明示解除の必要性と破損を表示する。ロックのもとで登録の形式・チェックサム・権限を検査し、破損は自動解除しない。会話 ID は利用者の宣言で本人認証ではなく、同一 OS ユーザーの意図的な偽装や記録の完全削除は防げない。登録・解除は macOS で利用でき、他 OS でも既存登録を無視して起動しない。登録は Memory 設定・承認・DB と独立する。Orca の会話 ID は `ORCA_AGENT_SESSION_ID` や Orca のセッション ID 表示で確認でき、同じ会話の2ターンで一致したが、再起動後の安定性は未検証。
