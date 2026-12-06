# COS オーケストレーターのセットアップと利用

**設定ファイル原本を直接整え、`cos` の 8 コア機能で設定確認・起動・記憶運用まで進める**

> **仕様の前提**：本書はオーナー承認済みの単一仕様（`~/.cos` と `~/COS` の分離・8 コア機能・設定ファイル原本主義）に基づく利用手順と原本例です。

## ディレクトリ構成

| 場所 | 変数（既定） | 内容 |
| --- | --- | --- |
| `~/.cos/` | `COS_HOME` | 設定・DB・内部データ専用（`config.toml`、`memory.toml`、`cos.sqlite3`、`redact.key`、`lock`、`backups/`、`logs/`、`state/`） |
| `~/COS/` | `COS_WORKSPACE` | 全体用作業場所（`AGENTS.md`、`AGENTS.cos.md`） |
| `~/COS/projects/<slug>/` | — | プロジェクト用作業場所（`AGENTS.md`、任意の `AGENTS.cos.md`、`project.md`、任意の `repos/`） |
| `~/COS/tasks/` | — | タスク・返却ファイル |
| `~/COS/local/` | — | 任意のローカルスタイル・スキル |

- `~/.cos/` にはプロジェクトフォルダ・`AGENTS.md`・`AGENTS.cos.md`・`tasks/`・`local/` を置きません。旧 `~/.cos-memory` / `AI_COMPANION_HOME` フォールバックは使用しません。

## 1. 導入：`cos`

1. `uv` がない端末では `brew install uv`
2. 導入を実行：

```sh
uv tool install /path/to/chief-of-staff              # 通常の導入
uv tool install --editable /path/to/chief-of-staff   # 開発中
cos --help
```

- `uv` がない場合は `pipx install [--editable] <パス>` または `python3 -m pip install --user [-e] <パス>`
- 更新：`uv tool install --reinstall <同じパス>`（`--editable` なら不要）
- 旧 `cos-memory` スクリプトは廃止済みです。

`COS_HOME`（既定 `~/.cos`）は現在のユーザーが所有するディレクトリとし、権限を `0700` にしてください。新規作成は `mkdir -m 700 ~/.cos` で行えます。既存ディレクトリは内容を確認してから権限を変更してください。

以下の設定例の `[review] provider = "pi"` を使う場合は、Pi CLI の導入とサブスクリプション認証が必要です。

`cos hook install claude` は `~/.claude/settings.json` に書き込み、`cos schedule install` は `~/Library/LaunchAgents/` に書き込み launchd に登録します。

## 2. 設定ファイルの作成（原本主義）

`cos` には対話セットアップや設定生成コマンド（`cos setup` / `cos init` / `cos project`）を置かず、以下の原本ファイルを直接作成・編集します。DB（`~/.cos/cos.sqlite3`）と `redact.key`（`~/.cos/redact.key`）は `cos chat sync` や `cos learn` などの Memory コマンド初回実行時に自動初期化されます。

### 2.1 `~/.cos/config.toml`（端末ごとのオーケストレーター設定）

テンプレート原本：[`src/cos_orchestrator/home/config.example.toml`](../../src/cos_orchestrator/home/config.example.toml)

```toml
# ~/.cos/config.toml — 端末ごとの設定
# 起動・委任のエージェントは --agent > [projects.<slug>] > [default] の順に決まる

[default]
agent = "claude"  # cos start が起動するエージェント（"claude", "codex", "pi"。antigravity は委任先専用）

# エージェントごとのモデルと effort（effort には model の指定が必要）
# [agents.claude]
# model = "claude-sonnet-4-5"
# effort = "medium"

# プロジェクトごとのエージェント指定（<slug> は ~/COS/projects/<slug>/ と一致）
# [projects.my-project]
# agent = "codex"

# 機能ごとの実行役（learn・ct_summary は pi/codex/claude/apple-fm、orchestrator は pi/codex/claude）
# [functions.learn]
# agent = "pi"
# model = "openai/gpt-6-luna"
```

### 2.2 `~/.cos/memory.toml`（COS Memory の取り込み・学習設定）

```toml
# ~/.cos/memory.toml — COS Memory の設定
[general]
timezone = "Asia/Tokyo"
nice = 10

# 取り込みと学習を許可するプロジェクト（ここに記載した paths 配下の会話のみ対象）
[[projects]]
id = "my-project"
paths = ["~/src/my-project"]
scope = "project"

[sources.codex]
enabled = true
root = "~/.codex/sessions"
globs = ["**/rollout-*.jsonl"]

[sources.claude_code]
enabled = true
root = "~/.claude/projects"
globs = ["*/*.jsonl", "*/*/subagents/agent-*.jsonl"]

[review]
provider = "pi"                 # pi / codex / claude / apple-fm / none
max_concurrent = 1
daily_token_budget = 200000     # 1日の上限（200,000 トークン）
```

### 2.3 `~/COS/projects/<slug>/project.md`（プロジェクト登録）

プロジェクトごとに `~/COS/projects/<slug>/project.md` を作成します。

```markdown
# My Project

- ルート: ~/src/my-project
- 説明: プロジェクトの概要・前提・対象範囲
```

- 必要に応じて同じフォルダに `~/COS/projects/<slug>/AGENTS.cos.md`（プロジェクト固有の個別ルール）や `repos/`（ワークスペース管理下のチェックアウト）を置けます。
- 対象リポジトリの `<project_root>/AGENTS.md`・`CLAUDE.md` は `cos` が作成・改変しません。

### 2.4 状態確認：`cos status`

設定が整ったら `cos status` を実行し、設定・登録プロジェクト・前回の `cos start` の記録と稼働中の範囲・スケジュール・不足項目を確認します（読み取り専用で設定や DB を変更しません）。

```sh
cos status
```

## 3. ルール境界と読込順

| ファイル | 区分 | 編集可否 | 役割 |
| --- | --- | --- | --- |
| `~/COS/AGENTS.md` | 製品ルール（全体用） | 不可（`cos` が配置） | スコープ分離・安全境界・COS Memory 規則 |
| `~/COS/projects/<slug>/AGENTS.md` | 製品ルール（プロジェクト用） | 不可（`cos` が配置） | スコープ分離・安全境界・COS Memory 規則 |
| `~/COS/AGENTS.cos.md` | 個別ルール（共通） | 可 | 確認粒度・返答形式・委任先等の作業スタイル |
| `~/COS/projects/<slug>/AGENTS.cos.md` | 個別ルール（固有・任意） | 可 | プロジェクト固有の作業スタイル（共通より優先） |
| `<project_root>/AGENTS.cos.md` | 個別ルール（固有・任意） | 可 | リポジトリ側に置く任意の個別ルール |

- 読込順：製品ルール `AGENTS.md` →（プロジェクト用なら `project.md`）→ `~/COS/AGENTS.cos.md` → `~/COS/projects/<slug>/AGENTS.cos.md` → `<project_root>/AGENTS.cos.md`。
- 個別ルールはプロジェクト固有を共通より優先します。安全境界（製品ルール）や対象プロジェクト自身の `AGENTS.md` / `CLAUDE.md` と競合する場合は、実行を止めて利用者に確認します。
- `cos` は対象作業場所に製品ルール `AGENTS.md` を単一仕様で配置します（置換/追記の確認ダイアログや退避ファイル `AGENTS.bak.md` は作りません）。`~/COS/AGENTS.cos.md` が未作成なら雛形を置き、既存の個別ルールは変更しません。

## 4. 起動：`cos` / `cos start`

```sh
cos                         # カレントディレクトリに応じて全体用またはプロジェクト用を起動
cos start --global          # 全体用（~/COS/）を起動
cos start --project <slug>  # プロジェクト用（~/COS/projects/<slug>/）を起動
cos start --agent codex     # 起動するエージェントをこの回だけ指定
cos start --print           # 起動や配置を行わず、起動コマンドと渡される指示内容だけを確認
```

- `cos start` はルールと記憶入口（hook・MCP）を配置し、最初の指示を作り、**いまのターミナル**でエージェントを起動します。起動先を選ぶ設定やオプション（旧 `--host`・`--worktree`・`--new`）はありません。
- Orca・herdr などで使うときは、タブ・ペインを開いてその中で `cos start` を実行します。`cos` は Orca・herdr を制御しません。タブ名の付与は、個別ルール（`AGENTS.cos.md`）や利用者のスクリプトで行います。
- 同じ範囲（全体、または同じプロジェクト）の `cos start` は同時に 1 つだけです。起動中にもう一度実行すると、何も配置・記録せずに起動中の pid・agent を表示して終了コード 3 で止まります（全体と各プロジェクト、別のプロジェクト同士は並行して起動できます）。ロックは `~/.cos/state/locks/` にあり、エージェントが終了すれば（異常終了でも）自動で解放されるため手で消す必要はありません。`cos status` では起動中の範囲が「稼働中（pid=… agent=…）」、登録中なら「稼働中（登録 agent=… agent_pid=… guard=…）」と表示されます。
- **再開したセッションの後付け登録（macOS のみ）**：`cos start` を経ずに再開したオーケストレーター（Orca の再開チャット、ターミナルの `claude --resume`・`codex resume`・Pi の再開など）は、そのままでは範囲ロックを持たないため、別の `cos start` が同じ範囲で成功してしまいます。次のように登録すると、そのセッションのプロセスが動いている間は同じ範囲の `cos start`・登録が終了コード 3 で拒否されます。

  ```sh
  cos start --attach --print                       # 読み取りのみ：祖先のエージェント（またはこの --pid）と作業フォルダから決まる範囲を表示
  cos start --attach --pid <pid> --project <slug>  # 登録（全体用は --global）。対象と範囲の明示が必須
  cos start --release --project <slug>             # 解除（エージェントは止めない）
  ```

  - 対象は同じ利用者の `claude`・`codex`・`pi` のプロセスで、作業フォルダが `~/COS/`（全体）または `~/COS/projects/<slug>/` と一致するものだけです。リポジトリや worktree で動くセッション（作業エージェント）は登録できません（終了コード 2）。
  - Orca のチャットでは、そのチャットのエージェントにシェルで `cos start --attach --print` を実行させて pid を確かめ、登録させます（Orca には問い合わせません）。ターミナルでは同じ操作をそのセッション内で行うか、別のターミナルから `--pid` で指定します。Codex・Pi のツールのシェルからの実行は未検証のため、うまくいかなければ別のターミナルから実行します。
  - 登録はそのプロセスの終了で終わります。セッションを閉じて再開した、Orca がプロセスを作り直したなど、プロセスが変わったら再登録が必要です。`/clear` のように同じプロセスのまま続く操作では登録は続きます。
  - 作業場所で、`cos start` でも登録でもないエージェントが動いていると、`cos start`・`--attach`・`cos status` が「注意」としてその pid を表示します（止めはしません）。それが使い続けたいオーケストレーターなら、そのセッションに `cos start --attach --print` で自分の pid を確かめてから登録してもらいます。同じフォルダで動かした作業エージェント（Worker）なら問題ありません。再開したセッションは新しい製品ルールを読んでいないことがあるため、登録は利用者が頼むか、別のターミナルから `--pid` で行います（自動では登録しません）。
  - **制限**：Orca のチャットは依頼の合間にプロセスごと無くなり、次の依頼で同じ会話が新しいプロセスとして再開されます。そのため Orca チャットの登録は依頼の合間に終わり、プロセスが無い間は検出もできず、その間の `cos start` は成功します。Orca チャットをオーケストレーターにするときは、二重起動の防止を登録に頼れません。
  - 見張りのプロセスだけが異常終了した場合、対象が生きている（または確認できない）間は `cos status` に「要確認」と出て、`cos start` と再登録は拒否されます。`cos start --release` で解除してください。
  - 登録はルール・記憶入口（hook・MCP）の配置や Memory の設定・承認を一切変えません。記憶入口は作業フォルダの project hook（resume）がそのまま担います。
- `cos start` が起動できるエージェントは `claude`・`codex`・`pi` です。`hermes` を指定すると「hermes は cos start 非対応（対応: codex, claude, pi）」と表示して終了コード 2 で止まります（Hermes の会話ログは `cos chat sync` で引き続き取り込めます）。
- Antigravity は委任先（Orca の Worker）専用です。`cos start` で指定すると、何も配置・起動せずに「antigravity は cos start 非対応（委任先専用）」と表示して終了コード 2 で止まります。
- 以前の設定に `host`（`[default]`・`[projects.<slug>]`）や `[orca]` テーブル（`stale_tab` など）が残っていると、設定誤り（終了コード 2）として消すべきキーを表示します。該当の行・テーブルを `~/.cos/config.toml` から削除してください。
- 開いたチャットに依頼を書くと、オーケストレーターが Goal・Context・Constraints・Done when に整理して作業担当へ委任し、返却を照合して報告します。

## 5. 記憶の同期・学習・知識・定期実行

```sh
cos chat sync                                        # 会話ログを取り込み二分木へ保存
cos chat view <log-id>                               # 会話の二分木 view を表示
cos chat mcp --log <log-id>                          # stdio MCP サーバーを起動
cos learn --limit 5                                  # 会話木から学習しプロジェクト知識を公開
cos knowledge list                                   # 公開中の知識と id を一覧
cos knowledge search <語>                            # 知識を検索
cos knowledge add "文" --project <slug>              # 手動で知識を追加
cos knowledge revoke <id> --reason "理由"            # オーナー指示で知識を取り消し
cos hook install claude                              # 最小フックの導入（status / uninstall も可）
cos schedule install --hour 7 --minute 0 --limit 30  # 毎朝 backup → chat sync → learn を自動実行
cos backup                                           # SQLite DB を ~/.cos/backups/ へ退避
```

- 取り消された知識は以後の起動に含まれず、次の `learn` でも再提案されません。
- 自動学習は許可プロジェクトの会話内容をサブスクリプション内の実行役へ送ります。日次上限（`daily_token_budget`、既定 200,000 トークン）に達すると停止し、翌日に再開します。
