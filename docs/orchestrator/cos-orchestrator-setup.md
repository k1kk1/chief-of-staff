# COS オーケストレーターのセットアップと利用

**設定ファイル原本を直接整え、`cos` の 10 コア機能で設定確認・起動・タスク管理・記憶運用まで進める**

> **仕様の前提**：本書はオーナー承認済みの単一仕様（`~/.cos` と `~/COS` の分離・10 コア機能・設定ファイル原本主義）に基づく利用手順と原本例です。

## ディレクトリ構成

| 場所 | 変数（既定） | 内容 |
| --- | --- | --- |
| `~/.cos/` | `COS_HOME` | 設定・DB・内部データ（`config.toml`、`memory.toml`、`cos.sqlite3`、`redact.key`、`lock`、`backups/`、`logs/`、`state/`）と、製品ルールの原本（`AGENTS.global.md`・`AGENTS.project.md`・`AGENTS.common.md`）。製品ルールはここから各作業場所へシンボリックリンクで配置される |
| `~/COS/` | `COS_WORKSPACE` | 全体用作業場所（`AGENTS.md`＝個別ルール、`AGENTS.global.md`＝製品ルールへのリンク） |
| `~/COS/projects/<slug>/` | — | プロジェクト用作業場所（`project.md`、`AGENTS.md`＝個別ルール、`AGENTS.project.md`・`AGENTS.common.md`＝製品ルールへのリンク、任意の `repos/`、タスク記録と worktree の `tasks/<task>/`） |
| `~/COS/tasks/<task>/` | — | 全体用タスクの記録（worktree は作らない） |

- `~/.cos/` にはプロジェクトフォルダ・`tasks/`・利用者の個別ルール（`AGENTS.md`）は置きません。置くのは製品ルールの原本だけです。旧 `~/.cos-memory` / `AI_COMPANION_HOME` フォールバックは使用しません。

## 1. 導入：`cos`

1. `uv` がない端末では `brew install uv`
2. chief-of-staff を作業場所 `~/COS/projects/chief-of-staff/repos/chief-of-staff` に clone して導入する（`cos` がまだ無い段階なので、ここだけ手で clone する）：

```sh
git clone git@github.com:k1kk1/chief-of-staff.git ~/COS/projects/chief-of-staff/repos/chief-of-staff
uv tool install ~/COS/projects/chief-of-staff/repos/chief-of-staff              # 通常の導入
uv tool install --editable ~/COS/projects/chief-of-staff/repos/chief-of-staff   # 開発中
cos --help
```

3. 2 章の `config.toml`・`memory.toml` を作ったあと、この clone を `cos project new chief-of-staff --root ~/COS/projects/chief-of-staff/repos/chief-of-staff --memory` で登録する（2.3）。既存の作業場所がある端末では、`cos status` の一覧に `chief-of-staff` が出ることを確かめる（2.4）

- `uv` がない場合は `pipx install [--editable] <パス>` または `python3 -m pip install --user [-e] <パス>`
- 更新：`uv tool install --reinstall <同じパス>`（`--editable` なら不要）
- 旧 `cos-memory` スクリプトは廃止済みです。

`COS_HOME`（既定 `~/.cos`）は現在のユーザーが所有するディレクトリとし、権限を `0700` にしてください。新規作成は `mkdir -m 700 ~/.cos` で行えます。既存ディレクトリは内容を確認してから権限を変更してください。

以下の設定例の `[review] provider = "pi"` を使う場合は、Pi CLI の導入とサブスクリプション認証が必要です。

`cos hook install claude|codex|pi` は利用者が明示的に実行したときだけ個人設定（`claude`: `~/.claude/settings.json` と `~/.claude.json`、`codex`: `~/.codex/hooks.json` と `~/.codex/config.toml`、`pi`: `~/.pi/agent/settings.json` と `~/.pi/agent/mcp.json`）へ書き込みます（`cos start` からは個人設定を変更しません）。`cos schedule install` は `~/Library/LaunchAgents/` に書き込み launchd に登録します。

## 2. 設定ファイルの作成（原本主義）

`cos` には対話セットアップや設定生成コマンド（`cos setup` / `cos init`）を置かず、以下の原本ファイルを直接作成・編集します。例外としてプロジェクト用作業場所と `project.md` は `cos project new` でも作れます（無いときだけ作り、既存は上書きしません。2.3）。DB（`~/.cos/cos.sqlite3`）と `redact.key`（`~/.cos/redact.key`）は `cos chat sync` や `cos learn` などの Memory コマンド初回実行時に自動初期化されます。

### 2.1 `~/.cos/config.toml`（端末ごとのオーケストレーター設定）

テンプレート原本：[`src/cos_orchestrator/home/config.example.toml`](../../src/cos_orchestrator/home/config.example.toml)

```toml
# ~/.cos/config.toml — 端末ごとの設定
# 起動・委任のエージェントは --agent > [projects.<slug>] > [default] の順に決まる

[default]
agent = "claude"  # cos start が起動するエージェント（"claude", "codex", "pi", "antigravity"）

# エージェントごとのモデルと effort（effort には model の指定が必要）
# [agents.claude]
# model = "claude-sonnet-4-5"
# effort = "medium"

# プロジェクトごとのエージェント指定（<slug> は ~/COS/projects/<slug>/ と一致）
# [projects.my-project]
# agent = "codex"

# 機能ごとの実行役（learn・ct_summary は pi/codex/claude/apple-fm、orchestrator は pi/codex/claude/antigravity）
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
# cos project new <slug> --memory が作業場所の [[projects]] を追記する（2.3）
[[projects]]
id = "my-project"
paths = ["~/COS/projects/my-project"]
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

プロジェクトの追加は `cos project new <slug> --clone <URL> --memory` を基本にします。リポジトリを `git clone` で手で取らず、clone・`project.md` の作成・`memory.toml` への登録を 1 回で行います。手で作業場所や `project.md` を作ると COS Memory に登録されないまま使われやすいため、手で clone した場合も `cos project new` で登録します。

```sh
cos project new my-project --clone <git-url> --memory   # 基本：repos/<name> へ clone してルートにし memory.toml へ [[projects]] を追記する
cos project show my-project                              # 登録内容・稼働・タスク件数を確認
cos status                                               # 一覧に出て「足りないもの」が「なし」であることを確かめる
```

**手で clone したリポジトリを登録する**

clone 済みのリポジトリは作業場所の `repos/` 直下に置き、`--root` でルートに指定して登録します。

```sh
mkdir -p ~/COS/projects/my-project/repos
mv <clone したフォルダ> ~/COS/projects/my-project/repos/my-project
cos project new my-project --root ~/COS/projects/my-project/repos/my-project --memory
cos status
```

- 作業場所・`repos/`・`tasks/`・個別ルールの雛形・製品ルールのリンクを作り、`project.md` は無いときだけ作ります。2 回目の実行では何も変わりません。すでに作業場所と `project.md` がある場合は `cos project new <slug> --memory` だけで `memory.toml` の登録が足されます（`cos project show <slug>` の `memory.toml:` が `未登録` かで確かめられます）。
- 既存の `project.md` のルートと `--root` が異なると終了コード 4 で止まり、何も変えません。
- `--memory` を付けたときだけ `memory.toml` に追記します（同じ `id` があれば何もせず、書く前に `~/.cos/backups/` へ控えます。`memory.toml` が無いと止まるので 2.2 を先に作ります）。付けないときは追記すべき `[[projects]]` を表示するので、2.2 の原本に手で足します。
- `cos task new` で worktree を作るには、ルートを作業場所の `repos/` 直下のリポジトリにします（`~/src` などの checkout からは worktree を作りません）。
- 登録後の `project.md` は `# 名前` と `- ルート:` を先頭に持ち、個別ルールは同じフォルダの `AGENTS.md` に書きます。対象リポジトリの `<project_root>/AGENTS.md`・`CLAUDE.md` は `cos` が作成・改変しません。

### 2.4 状態確認：`cos status`

設定が整ったら、またプロジェクトを追加したら `cos status` を実行し、設定・登録プロジェクト・前回の `cos start` の記録と稼働中の範囲・スケジュール・不足項目を確認します（読み取り専用で設定や DB を変更しません）。追加したプロジェクトが一覧に出て、末尾の「足りないもの」が「なし」であることを確かめます。

```sh
cos status
```

## 3. ルールファイルと配置

| ファイル | 区分 | 編集可否 | 置き場所 |
| --- | --- | --- | --- |
| `AGENTS.global.md` | 製品ルール（全体用） | 不可 | 原本は `~/.cos`、全体用作業場所へリンク |
| `AGENTS.project.md` | 製品ルール（プロジェクト用） | 不可 | 原本は `~/.cos`、プロジェクト用作業場所へリンク |
| `AGENTS.common.md` | 製品ルール（プロジェクト共通） | 不可 | 原本は `~/.cos`、プロジェクト用作業場所へリンク |
| `AGENTS.md` | 個別ルール | 可 | 各作業場所 |

- 配置は `cos start` が行います。製品ルールの原本を `~/.cos` にコピーし（差分があれば更新）、各作業場所へ同名でシンボリックリンクを張ります。個別ルール `AGENTS.md` が無ければ雛形を作成し（上書きしません）、製品ルールへの参照行が無ければ追加します。`AGENTS.md` がシンボリックリンクの場合は触りません。
- 製品ルールのリンクは、起動した範囲に関係なく全体用 `~/COS/` と登録済み全プロジェクトの `~/COS/projects/<slug>/` について毎回確認し、実ファイル・リンク切れ・別の場所を指すリンクを原本へのリンクに張り直します（個別ルール `AGENTS.md` を確認・作成するのは起動した範囲と全体用だけです）。原本と内容の異なる実ファイルは `AGENTS.<scope>.md.bak`（既にあれば `.bak.2` 以降。名前は排他的に確保し、既存の控えを上書きしません）に控えてから張り直し、張り直した場所を起動時に表示します。対象は全体用と `~/COS/projects/` 配下の実ディレクトリだけで、シンボリックリンクの作業場所（外部を指す等）には書きません（そのプロジェクトの `cos start` も配置前に止まります）。起動していないプロジェクトが権限などで張り直せないときは注意を表示して起動を続け、起動する範囲で失敗したときは起動しません。
- `cos status` は全体用と各登録プロジェクトの製品ルールごとに、リンクでない（コピー／内容が異なる）・リンク切れ・別の場所を指す・無い・確認できない（権限など）・`~/.cos` の原本が無い、およびシンボリックリンクの作業場所・読めない作業場所を「足りないもの」に直し方とともに表示します（読み取り専用で、何も張り直しません）。正常なら何も出ません。
- 製品ルールは作業場所へコピーしません。`~/COS` を `cp -L`・`rsync -L`・同期ツールなどで別の Mac へ移すとリンクが実ファイルになることがあるため、移した後は `cos status` で確認し、出ていれば `cos start` を 1 回実行します。
- 製品ルールに書くのは COS の機能とルールの読み込みに関することだけです。プロジェクトの構成や進め方は個別ルールに書きます。
- 対象プロジェクトの `<project_root>/AGENTS.md`・`CLAUDE.md` は `cos` が作成・改変しません。
- 旧方式（`AGENTS.md` が製品ルールのコピー、個別ルールは `AGENTS.cos.md`）からの移行はコマンド側では行いません。移行スキル `cos-rules-migration`（リポジトリの `skills/cos-rules-migration/SKILL.md`）の手順に従います。
  - Claude Code：`mkdir -p ~/.claude/skills && ln -s <chief-of-staff>/skills/cos-rules-migration ~/.claude/skills/` で個人スキルに入れ、「COS のルールを新方式に移行して」と頼みます。
  - Codex・pi・Antigravity など：各ツールの個人スキル置き場へ同じ directory をリンクするか、エージェントに「`<chief-of-staff>/skills/cos-rules-migration/SKILL.md` を読んで、その手順で COS のルールを移行して」と頼みます（SKILL.md は通常の Markdown なので、どのエージェントでも読めます）。
  - スキルは事前の控え（`~/.cos/backups/rules-migration-<日付>/`）、旧 `AGENTS.md` の判定、`AGENTS.cos.md` の引き継ぎ、旧製品ルールの安全境界の引き継ぎ確認、製品ルールのリンク化（コピーしない）、`cos status` と `ls -l` による事後確認を行います。

- 個別ルールの内容は利用者が自由に書きます。製品側では運用ルールを定めません。

## 4. 起動：`cos` / `cos start`

```sh
cos                         # カレントディレクトリに応じて全体用またはプロジェクト用を起動
cos start --global          # 全体用（~/COS/）を起動
cos start --project <slug>  # プロジェクト用（~/COS/projects/<slug>/）を起動
cos start --project <slug> --resume  # 直前の会話の続きから起動（続けられなければ警告して新しい会話）
cos start --agent codex     # 起動するエージェントをこの回だけ指定
cos start --prompt-file f.md  # 最初の指示の末尾にファイルの内容を足す（複数可）
cos start --print           # 起動や配置を行わず、起動コマンドと渡される指示内容だけを確認
```

- `cos start` はルールと記憶入口（hook・MCP）を配置し、最初の指示を作り、**いまのターミナル**でエージェントを起動します。起動先を選ぶ設定やオプション（旧 `--host`・`--worktree`・`--new`）はありません。
- `cos` のコアは Orca・Herdr App などのホストを制御しません。Orca などでは、タブ・ペインを開いてその中で `cos start` を実行します。タブ名を付けたい場合は、任意で個別ルール（`AGENTS.md`）や利用者のスクリプトで行います。
- Herdr App では cos-herdr-app の連携層 `herdr-cos` を使います。`herdr-cos project open <slug>` がプロジェクトのスペースとオーケストレーターのタブ（中で `cos start --project <slug>`）を開き、名前も自動で付けます。`herdr-cos` の導入と使い方は [cos-herdr-app](https://github.com/k1kk1/cos-herdr-app) の README、手順と Orca との違いは [Herdr App での COS 利用](https://github.com/k1kk1/cos-herdr-app/blob/main/docs/operation.md)、依頼ごとの動きの図解は [cos と Herdr App 連携](https://github.com/k1kk1/cos-herdr-app/blob/main/docs/guide.html) を参照してください。
- 同じ範囲（全体、または同じプロジェクト）の `cos start` は同時に 1 つだけです。起動中にもう一度実行すると、何も配置・記録せずに範囲ロック使用中と表示して終了コード 3 で止まります（全体と各プロジェクト、別のプロジェクト同士は並行して起動できます）。ロックは `~/.cos/state/locks/` にあり、エージェントが終了すれば（異常終了でも）自動で解放されるため手で消す必要はありません。`cos status` では起動中の範囲が通常起動時は「稼働中（pid=… agent=…、情報は参考）」、その他のロック保持中は「範囲ロック使用中（起動または登録操作）」と表示されます。
- `cos start` が起動できるエージェントは `claude`・`codex`・`pi`・`antigravity` です。`hermes` を指定すると「hermes は cos start 非対応（対応: codex, claude, pi, antigravity）」と表示して終了コード 2 で止まります（Hermes の会話ログは `cos chat sync` で引き続き取り込めます）。
- Antigravity は `cos start --agent antigravity`（または設定の agent）で `agy` を起動します。記憶入口は作業場所の `.agents/plugins/cos-memory/` に置かれ、`~/.gemini/` の個人設定は変更しません。初回は Antigravity が作業フォルダの信頼と `cos-memory` MCP ツールの許可を確認します。
- 以前の設定に `host`（`[default]`・`[projects.<slug>]`）や `[orca]` テーブル（`stale_tab` など）が残っていると、設定誤り（終了コード 2）として消すべきキーを表示します。該当の行・テーブルを `~/.cos/config.toml` から削除してください。
- 開いたチャットに依頼を書くと、オーケストレーターが依頼を整理して作業担当へ委任し、返却を照合して報告します（整理の型は個別ルールで任意に指定できます。例：Goal・Context・Constraints・Done when）。

## 5. タスクの作成・起動・完了・片付け：`cos task`

`cos task` はタスクの記録（`task.json`）と worktree を作り、タスクのセッションを起動・再開して状態と進捗を記録します。委任の判断と返却の照合はこれまでどおりオーケストレーターが個別ルールとスキルで行います。`update --worktree` は Phase 3 で実装予定で、それまでは使えません。仕様は [`cos project`・`cos task` 基本設計](cos-project-task-design.md) を正とします。

```sh
cos task new fix-login-20261209 --project my-project --title "ログイン修正" --brief brief.md  # 記録と worktree を作る
cos task list --project my-project                       # 状態・進捗の一覧（task.json のない旧タスクは legacy）
cos task show fix-login-20261209 --project my-project    # 1 件の詳細・リードと各セッションの稼働
cos task start fix-login-20261209 --project my-project   # リードをいまのターミナルで起動（--role lead が既定）
cos task start fix-login-20261209 --project my-project --role impl --parent s1 --prompt-file impl.md  # ワーカーを担当の依頼つきで起動（同時に複数可）
cos task update fix-login-20261209 --progress 2/5 --note "実装中"  # 進捗の記録
cos task resume fix-login-20261209 --project my-project  # 中断・完了・片付け後のタスクを会話の続きから再開
cos task resume fix-login-20261209 --project my-project --new  # 会話を引き継がず新しい会話で再開
cos task done fix-login-20261209                         # 完了の記録（何も削除しない）
cos task clean fix-login-20261209                        # 削除の計画を表示（何も消さない）
cos task clean fix-login-20261209 --yes                  # 計画を確認・承認した後に worktree とマージ済みブランチを削除
```

1. **作成**：`cos task new` が `tasks/<task>/task.json` と `tasks/<task>/worktrees/<repo>/`（ブランチ `task/<task>`）を作ります。`repos/<repo>` の checkout は変わりません。同じ引数の再実行は既存を返し、引数が食い違うと終了コード 4 です。`--global` の全体用タスクは `~/COS/tasks/<task>/` に記録だけを作ります。
2. **起動**：`cos task start` が worktree へ移り、最初の指示を作ってエージェントを起動し、起動と終了を記録します。リードには `brief.md` の内容、ワーカーには `--prompt-file` の内容（担当の依頼）が入り、担当の依頼の控えは `briefs/<セッション>-<役割>.md` に残ります。リードはタスクごとに 1 つで、動いているときは何も記録せず終了コード 3 で止まります。ワーカーは `--role <役割>`（例：`impl`・`review`）で起動し、同じタスクでいくつでも同時に動かせます。`--parent <セッション ID>` で起動元、`--retry-of <セッション ID>` で再試行の元を記録します。
3. **進捗**：起動したエージェントには `COS_TASK`・`COS_PROJECT`・`COS_SESSION`・`COS_ROLE` が渡り、セッションの中では `cos task update --progress 2/5 --note "…"`・`--report <file>`・`--status waiting` をタスク ID なしで実行できます（最初の指示にも使い方が入ります）。状態は `planned`→`active`、`active`⇄`waiting`、どこからでも `abandoned` に移せます。報告は `reports/<セッション>-<役割>-<回数>.md`（例：`reports/s1-lead-1.md`）に、書くたびに分けて残します。次に書くパスは最初の指示に入り、`cos task update` の結果にも出ます。タスクの `report` はリードの最新の報告を指し、ワーカーの報告は `sessions[].report` に残ります。
4. **再開**：`cos task resume` が状態を `active` に戻し（`done`・`cleaned` からも。`abandoned` は不可）、同じ役割の直前のセッションの会話を続きから開きます（claude は `--resume`、pi は同じ `--session-id`、codex は `codex resume`）。記録した会話が保存先に見つからないとき（起動直後に閉じたなど）は新しい会話で起動し、そのことを警告（`conversation_missing`）に出します。会話 ID がないとき（antigravity など）も新しく起動し、最初の指示に再開であること・進捗のメモ・前の報告の内容を入れます。片付け後は同じ場所に worktree を作り直してから起動します（ブランチが残っていればそれを使い、なければ `repos/` の今の HEAD から作ります。作り直せなければ何も変えません）。タブを閉じたなどで記録を閉じずに終わったセッションは「中断」と表示され、次に記録するコマンドが気づいた時刻で閉じます。`--agent` を省くと前のセッションと同じエージェントを使います。会話が長くなったときなどは `--new` を付けると、同じエージェントの新しい会話に依頼・前の報告・進捗のメモを渡して始めます。
5. **完了**：`cos task done` が `active`・`waiting` から完了を記録します。リードが動いているときは終了コード 4 で、`--force` で記録だけ完了にできます。
6. **片付け**：`cos task clean` は既定で削除の計画だけを表示します。確認して承認した後に `--yes` で worktree を消し、マージ済みのブランチだけを削除します。完了していないタスク・未コミット変更・未マージのコミット・稼働中のセッション（リードとワーカー）があると何も消さずに終了コード 4 で止まります。マージ済みかは `repos/<repo>` の今の HEAD で判断するので、GitHub で取り込んだときは先に `repos/<repo>` を更新します。squash や rebase で取り込んだものは、内容が HEAD に入っていれば `--force` なしで worktree を消します（ブランチは残ります）。内容が違うまま worktree だけ消すときは `--force` を使います（ブランチは残り、どのブランチにもないコミットは `<ブランチ>-detached` に退避します）。未コミットの変更は `--force` でも消さないので、コミットするか自分で捨ててから実行します。タスクの記録・`repos/`・会話ログと知識は消えません。

タスクのセッションと作業場所のルール

- `~/COS/AGENTS.md`・`~/COS/projects/<slug>/AGENTS.md` はオーケストレーター用です。`cos task start|resume` は、作業フォルダより上で `~/COS` までにある指示ファイル（`AGENTS.md`・`CLAUDE.md` など）をセッションに読ませません。claude には `--settings` の `claudeMdExcludes`、pi には同梱の拡張（`-e`）で外し、codex・antigravity は元から読まないので何もしません。リポジトリ自身の `AGENTS.md`・`CLAUDE.md` と各エージェントの個人設定（`~/.claude/CLAUDE.md` など）はそのまま読みます。
- タスクのセッションにも当てたい決まり（安全境界など）は、`~/COS/AGENTS.task.md` かプロジェクトの作業場所の `AGENTS.task.md` に書きます。あれば最初の指示から読ませます（中身は利用者が決め、`cos` は作りません）。
- `cos` が起動しないセッション（Orca のワーカーなど）には効かないので、必要なら個別ルールの先頭に「オーケストレーター以外は適用しない」節を書き分けます。
- 起動するエージェントの記憶の入口（`cos hook status <agent>` の `installed`）が入っていないと、起動前に `cos hook install <agent>` を勧める 1 行を表示します（起動は続け、個人設定は変えません）。

連携層とその他

- `cos task start|resume --print --json` は起動計画（`cos.launch-plan/1`）を返し、リードのロックの状態（`lock_state`）・外すルール（`rules`）・警告（`warnings`）を含みます。`cos start --print --json` も `lock_state` を返します。
- Herdr App では cos-herdr-app の `herdr-cos` がタブとペインを開いて、その中で上の `cos task` を実行します。完了の待ち合わせ（`herdr-cos task wait`）・完了にして閉じる（`task done --close`）・片付け（`task clean`）もここにあります。役割ごとの手順は `herdr-cos` が `--guide-file`・`--prompt-file` で最初の指示に足すので、端末から直接起動したセッションには入りません。
- Orca など別の場所に worktree を置く場合は `--no-worktree` で作ります。外部の worktree を `cos task update --worktree <path>` で記録に足すのは Phase 3 です。
- `task.json` のない既存のタスクフォルダは移行されず、`cos task list` に `legacy` として表示されるだけです。

## 6. 記憶の同期・学習・知識・定期実行

```sh
cos chat sync                                        # 会話ログを取り込み二分木へ保存
cos chat view <log-id>                               # 会話の二分木 view を表示
cos chat mcp --log <log-id>                          # stdio MCP サーバーを起動
cos learn --limit 5                                  # 会話木から学習しプロジェクト知識を公開
cos knowledge list                                   # 公開中の知識と id を一覧
cos knowledge search <語>                            # 知識を検索
cos knowledge add "文" --project <slug>              # 手動で知識を追加
cos knowledge revoke <id> --reason "理由"            # オーナー指示で知識を取り消し
cos hook install claude                              # claude / codex / pi の最小入口と MCP を導入（status / uninstall も可）
cos schedule install --hour 7 --minute 0 --limit 30  # 毎朝 backup → chat sync → learn を自動実行
cos backup                                           # SQLite DB を ~/.cos/backups/ へ退避
```

- **通常セッション・Worker 向けの `cos hook`**：
  - `cos hook install {claude,codex,pi}`（`--project-dir` 省略）を一度実行すると、個人設定に `worker` 入口フックと `cos-memory` MCP（`--scope cwd`）が登録されます。Orca Worker や通常セッションでは実行時 `cwd` から `memory.toml` の `[[projects]]`（path 最長一致 → git common-dir 一意一致）を解決してその project 範囲だけを参照し、未登録ディレクトリや複数 project に跨がる曖昧な位置では空範囲（fail-closed）になります。
  - `worker` 既定ポリシー（`delta = false`）では `UserPromptSubmit` ごとに `cos chat sync` を走らせません。また `cos start` が配置した作業場所設定があるフォルダでは global hook 側が自動で重複注入を抑止します。
  - `cos hook status {claude,codex,pi}` で hook と MCP の登録状態・scope・実行パス切れ（`uv tool` 再インストール後など）を確認でき、`cos hook uninstall {claude,codex,pi}` で利用者の既存設定を残したまま COS 管理分だけを外せます。
  - 注意：セッション開始直後は自セッションのログが未取込のため `view` が空になることがあり、Worker では主に `memory_search` / `memory_logs` / `memory_zoom` での過去参照が有効です。また秘匿化後の過去会話が対象エージェントのモデル入力へ流れる点に留意してください。Antigravity は現在 `cos hook` 未実装のため、`cos start --agent antigravity` の作業場所 plugin（`.agents/plugins/cos-memory/`）または依頼文でのコンテキスト受け渡しを利用してください。
- 取り消された知識は以後の起動に含まれず、次の `learn` でも再提案されません。
- 自動学習は許可プロジェクトの会話内容をサブスクリプション内の実行役へ送ります。日次上限（`daily_token_budget`、既定 200,000 トークン）に達すると停止し、翌日に再開します。


## 会話の明示登録

既存の会話は `cos start --attach --source <名前空間> --session-id <会話ID> --global|--project <slug>` で明示登録し、同じ範囲・名前空間・ID を指定した `--release` で明示解除する。登録はプロセス終了を越えて保持され、同じ範囲の起動と登録を拒否する。`cos status` は明示解除の必要性と破損を表示する。ロックのもとで登録の形式・チェックサム・権限を検査し、破損は自動解除しない。会話 ID は利用者の宣言で本人認証ではなく、同一 OS ユーザーの意図的な偽装や記録の完全削除は防げない。登録・解除は macOS で利用でき、他 OS でも既存登録を無視して起動しない。登録は Memory 設定・承認・DB と独立する。Orca の会話 ID は `ORCA_AGENT_SESSION_ID` や Orca のセッション ID 表示で確認でき、同じ会話の2ターンで一致したが、再起動後の安定性は未検証。
