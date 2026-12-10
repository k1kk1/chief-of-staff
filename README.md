# Chief of Staff

**AI エージェントへの作業の依頼と 会話から学んだ知識の再利用を 1つの `cos` コマンドで行うツール**

2つの機能で構成

- COS オーケストレーター：依頼を整理して作業エージェントへ渡し 戻った結果を完了条件と照らして報告
- COS Memory：Codex・Claude Code・Pi・Hermes の会話ログを取り込み 二分木と知識にして次の作業へ渡す

## 必要なもの

- macOS（毎朝の自動実行は launchd を使用）
- Python 3.11 以上（標準ライブラリだけで動作）
- 使う AI エージェントのいずれか1つ以上：Claude Code・Codex・Pi・Antigravity（Hermes は会話ログの取り込みだけに対応し `cos start` では起動しない）
- ターミナル（`cos start` はいまのターミナルでエージェントを起動する。Orca・herdr などではタブ・ペインを開いてその中で実行する）

## 導入

1コマンドで公開コマンド `cos` が入り `PYTHONPATH` なしでどこからでも動く（uv がなければ `brew install uv`）。旧 `cos-memory` 実行スクリプトは廃止され、実行時互換性はありません。

`cos` がまだ無い端末では、chief-of-staff を作業場所 `~/COS/projects/chief-of-staff/repos/chief-of-staff` に clone してから導入します。

```sh
git clone git@github.com:k1kk1/chief-of-staff.git ~/COS/projects/chief-of-staff/repos/chief-of-staff
uv tool install ~/COS/projects/chief-of-staff/repos/chief-of-staff              # 通常の導入
uv tool install --editable ~/COS/projects/chief-of-staff/repos/chief-of-staff   # 開発中 リポジトリの変更がそのまま反映
cos --help
```

導入して `~/.cos/memory.toml` を作ったら（[はじめての設定](#はじめての設定設定ファイル原本主義)）、この clone を `cos project new chief-of-staff --root ~/COS/projects/chief-of-staff/repos/chief-of-staff --memory` で COS のプロジェクトとして登録します。既存の作業場所がある端末では、`cos status` の一覧に `chief-of-staff` が出ることを確かめます。

- uv がない場合：`pipx install [--editable] <パス>` または `python3 -m pip install --user [-e] <パス>`
- 更新：`uv tool install --reinstall <同じパス>`（`--editable` なら不要）
- 既存登録済み hook・launchd は自動変更しません。

`COS_HOME`（既定 `~/.cos`）は現在のユーザーが所有するディレクトリとし、権限を `0700` にしてください。新規作成は `mkdir -m 700 ~/.cos` で行えます。既存ディレクトリは内容を確認してから権限を変更してください。

以下の設定例の `[review] provider = "pi"` を使う場合は、Pi CLI の導入とサブスクリプション認証が必要です。

`cos hook install claude` は `~/.claude/settings.json` に書き込み、`cos schedule install` は `~/Library/LaunchAgents/` に書き込み launchd に登録します。

## はじめての設定（設定ファイル原本主義）

`cos` は対話セットアップ（`cos setup` / `cos init`）を持たず、原本ファイルを直接編集して設定します（`cos project new` は `project.md` が無いときだけ作り、既存は上書きしません）。DB（`~/.cos/cos.sqlite3`）と鍵（`~/.cos/redact.key`）は `cos chat sync` や `cos learn` などの Memory コマンド初回実行時に自動初期化されます。

1. `~/.cos/config.toml` を作成（原本例：[`src/cos_orchestrator/home/config.example.toml`](src/cos_orchestrator/home/config.example.toml)）：

```toml
[default]
agent = "claude"
```

2. `~/.cos/memory.toml` を作成（許可プロジェクトの `[[projects]]` は手順 3 の `cos project new --memory` が追記する。下の `[[projects]]` はその形の例）：

```toml
[general]
timezone = "Asia/Tokyo"

[[projects]]
id = "my-project"
paths = ["~/COS/projects/my-project"]
scope = "project"

[review]
provider = "pi"
daily_token_budget = 200000
```

3. プロジェクトを `cos project new` で追加する。リポジトリは `git clone` で手で取らず、clone と登録を同時に行う：

```sh
cos project new <slug> --clone <URL> --memory
```

`~/COS/projects/<slug>/` に作業場所と `project.md` を作り、`repos/<名前>` へ clone してルートにし、`--memory` で `memory.toml` に `[[projects]]` を追記します。手で clone してしまったリポジトリは `~/COS/projects/<slug>/repos/` に置いてから `cos project new <slug> --root ~/COS/projects/<slug>/repos/<名前> --memory` で登録します。

4. `cos status` で設定・登録プロジェクト・セッション（稼働中の範囲を含む）・不足項目を確認する（読み取り専用）。追加したプロジェクトが一覧に出て、「足りないもの」が「なし」であれば完了です

詳しい設定例とルールの配置は [セットアップと利用](docs/orchestrator/cos-orchestrator-setup.md) を参照してください。

## 10 のコアコマンド

| コマンド | 役割 |
| --- | --- |
| `cos` / `cos start` | 全体用（`~/COS/`）またはプロジェクト用（`~/COS/projects/<slug>/`）オーケストレーターを、ルールと記憶入口を配置していまのターミナルで起動（同じ範囲の二重起動は終了コード 3 で拒否）。`cos start` を経ずに再開したセッションは `--attach --source <source> --session-id <id> --global\|--project <slug>` で登録、`--release` で解除（macOS のみ） |
| `cos status` | 設定・プロジェクト・セッション・定期実行・不足項目を読み取り専用で表示 |
| `cos chat sync \| view \| mcp` | 会話ログの取り込み・二分木 view 表示・stdio MCP サーバー |
| `cos learn` | 会話木から学習しプロジェクト知識を公開（日次 200,000 トークン上限） |
| `cos knowledge list \| search \| add \| revoke` | 公開知識の一覧・検索・手動追加・本人指示による理由付き取り消し |
| `cos hook` | 会話入口・MCP フックの導入・状態確認・削除 |
| `cos schedule` | macOS launchd による毎日の DB バックアップ + `chat sync` + `learn` |
| `cos backup` | SQLite DB の安全なバックアップを作成 |
| `cos project new \| list \| show` | プロジェクト用作業場所と `project.md` を無いときだけ作成し、登録内容を表示 |
| `cos task new \| list \| show \| start \| resume \| update \| done \| clean` | タスク記録と worktree の作成・タスクのセッションの起動と記録・承認後の片付け（`start` は `--role` でリードとワーカーを起動し、作業場所のオーケストレーター用ルールを読ませない。`resume` は会話の続きから、`resume --new` は新しい会話で再開する。完了・片付け後のタスクも再開できる。`clean` は計画を示し、`--yes` で worktree と取り込み済みのブランチだけを消す。仕様：[`cos project`・`cos task` 基本設計](docs/orchestrator/cos-project-task-design.md)） |

```sh
cos                                                  # 今の場所に応じてオーケストレーターを起動
cos start --global                                   # 全体用（~/COS/）を起動
cos start --global --resume                          # 直前の会話の続きから起動
cos start --attach --source orca --session-id <id> --project <slug>  # 会話の明示登録（macOS）
cos start --release --source orca --session-id <id> --project <slug> # 利用終了時に明示解除
cos status                                           # 設定と状態を確認
cos chat sync                                        # 会話を取り込み
cos learn --limit 5                                  # 会話木から学習し知識を作る
cos knowledge list                                   # 公開中の知識と id
cos knowledge revoke <id> --reason "理由"            # 誤った知識を取り消す
cos hook install claude                              # 最小フックの導入
cos schedule install --hour 7 --minute 0 --limit 30  # 毎朝 7:00 に自動バックアップ・同期・学習
cos backup                                           # DB バックアップ
```

- 自動学習は 許可プロジェクトの会話の要約を確認なしにサブスクリプション内の実行役へ送ります。
- 1日のトークン上限（`daily_token_budget`、既定 200,000 トークン）に達すると止まり 翌日に続きから再開します。

## 保存先とルール境界

- **`~/.cos/`（`COS_HOME`）**：内部設定・DB（`config.toml`、`memory.toml`、`cos.sqlite3`、`redact.key`、`lock`、`backups/`、`logs/`、`state/`）と製品ルールの原本（`AGENTS.global.md`・`AGENTS.project.md`・`AGENTS.common.md`）
- **`~/COS/`（`COS_WORKSPACE`）**：人間向け作業場所とルール
  - 全体用：`~/COS/AGENTS.md`（個別ルール）・`~/COS/AGENTS.global.md`（製品ルールへのリンク・編集不可）
  - プロジェクト用：`~/COS/projects/<slug>/AGENTS.md`（個別ルール）・`AGENTS.project.md`・`AGENTS.common.md`（製品ルールへのリンク・編集不可）・`project.md`・任意の `repos/`
- 個別ルールは各作業場所の `AGENTS.md` です。無ければ雛形が置かれ、製品ルールへの参照行が自動で追加されます。`cos` は利用者の内容を上書きしません。

対象プロジェクトの `<project_root>/AGENTS.md`・`CLAUDE.md` は作成・改変しません。

## ライセンス

本プロジェクトは [MIT License](LICENSE) で公開しています。第三者の依存物には、それぞれのライセンスが適用されます（wiki の依存物は [`wiki/package-lock.json`](wiki/package-lock.json) を参照）。

会話木と view の設計は OptChat と pi-optchat を参考にしています。参照版・権利条件・確認範囲は [第三者出典](docs/THIRD-PARTY.md) を参照してください。

## 開発者向け

- 開発規則：[`AGENTS.md`](AGENTS.md)
- 要件・設計の入口：[製品要件](docs/requirements.md)・[COS コマンド要件](docs/orchestrator/cos-command-requirements.md)・[COS コマンド基本設計](docs/orchestrator/cos-command-basic-design.md)
- 利用手順と原本例：[セットアップと利用](docs/orchestrator/cos-orchestrator-setup.md)
- Herdr App 連携：別リポジトリ [cos-herdr-app](https://github.com/k1kk1/cos-herdr-app)（CLI `herdr-cos` と Mod・[Herdr App での COS 利用](https://github.com/k1kk1/cos-herdr-app/blob/main/docs/operation.md)・図解 [cos と Herdr App 連携](https://github.com/k1kk1/cos-herdr-app/blob/main/docs/guide.html)）
- 統合確認：`./check.sh`
- パッケージ：`cos_command`（公開入口 `cos`）・`cos_memory`（内部実装）・`cos_orchestrator`

Memory の仕様書の参照順（上ほど優先。概要は Memory 要件定義書を置き換えない）

1. [Memory 要件定義書](docs/memory/requirements-v1.3.md)（本文 v2.0）
2. [基本設計書](docs/memory/basic-design-v1.0.md)（本文 v2.2）
3. [詳細設計書](docs/memory/detailed-design-v1.0.md)（本文 v1.6・履歴参照）
4. [Design Rationale](docs/memory/design-rationale-v1.3.md)（本文 v1.5 要件定義書の付録Aの正本・設計根拠）

引き継ぎ時の注意

- Hermes Agent は実行時に依存しない コードやプロンプトのコピー・機械的な移植は禁止
- 資料の「確定方針」「推奨案」「要検証」を区別し 推奨案と要検証を確定仕様として扱わない
