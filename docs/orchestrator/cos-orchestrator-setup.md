# COS オーケストレーターのセットアップと利用

**設定ファイル原本を直接整え、`cos` の 8 コア機能で設定確認・起動・記憶運用まで進める**

> **仕様の前提**：本書はオーナー承認済みの単一仕様（`~/.cos` と `~/COS` の分離・8 コア機能・設定ファイル原本主義）に基づく利用手順と原本例です。

## ディレクトリ構成

| 場所 | 変数（既定） | 内容 |
| --- | --- | --- |
| `~/.cos/` | `COS_HOME` | 設定・DB・内部データ（`config.toml`、`memory.toml`、`cos.sqlite3`、`redact.key`、`lock`、`backups/`、`logs/`、`state/`）と、製品ルールの原本（`AGENTS.global.md`・`AGENTS.project.md`・`AGENTS.common.md`）。製品ルールはここから各作業場所へシンボリックリンクで配置される |
| `~/COS/` | `COS_WORKSPACE` | 全体用作業場所（`AGENTS.md`、任意の `AGENTS.cos.md`） |
| `~/COS/projects/<slug>/` | — | プロジェクト用作業場所（`AGENTS.md`、任意の `AGENTS.cos.md`、`project.md`、任意の `repos/`） |
| `~/COS/tasks/` | — | タスク・返却ファイル |

- `~/.cos/` にはプロジェクトフォルダ・`tasks/`・利用者の個別ルール（`AGENTS.md`）は置きません。置くのは製品ルールの原本だけです。旧 `~/.cos-memory` / `AI_COMPANION_HOME` フォールバックは使用しません。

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

`cos hook install claude|codex|pi` は利用者が明示的に実行したときだけ個人設定（`claude`: `~/.claude/settings.json` と `~/.claude.json`、`codex`: `~/.codex/hooks.json` と `~/.codex/config.toml`、`pi`: `~/.pi/agent/settings.json` と `~/.pi/agent/mcp.json`）へ書き込みます（`cos start` からは個人設定を変更しません）。`cos schedule install` は `~/Library/LaunchAgents/` に書き込み launchd に登録します。

## 2. 設定ファイルの作成（原本主義）

`cos` には対話セットアップや設定生成コマンド（`cos setup` / `cos init` / `cos project`）を置かず、以下の原本ファイルを直接作成・編集します。DB（`~/.cos/cos.sqlite3`）と `redact.key`（`~/.cos/redact.key`）は `cos chat sync` や `cos learn` などの Memory コマンド初回実行時に自動初期化されます。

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
| `~/COS/AGENTS.cos.md` | 個別ルール（共通・任意） | 可（利用者が作成） | 確認粒度・返答形式・委任先等の作業スタイル |
| `~/COS/projects/<slug>/AGENTS.cos.md` | 個別ルール（固有・任意） | 可（利用者が作成） | プロジェクト固有の作業スタイル（共通より優先） |

- 読込順：製品ルール `AGENTS.md` →（プロジェクト用なら `project.md`）→ `~/COS/AGENTS.cos.md` → `~/COS/projects/<slug>/AGENTS.cos.md`（個別ルールはあれば読む）。
- 個別ルールの優先順は「プロジェクト固有 > 共通」の 2 層です。安全境界（製品ルール）や対象プロジェクト自身の `AGENTS.md` / `CLAUDE.md` と競合する場合は、実行を止めて利用者に確認します。
- `cos` は対象作業場所に製品ルール `AGENTS.md` だけを単一仕様で配置します（置換/追記の確認ダイアログや退避ファイル `AGENTS.bak.md` は作りません）。
- `AGENTS.cos.md` は利用者が作業場所に任意で置くユーザーカスタムファイルです。`cos` は雛形の配置・自動生成・上書き・削除・Git 管理を行いません。製品リポジトリや対象プロジェクトのリポジトリには置きません。
- 製品ルールは仕組みと安全境界だけを定め、特定のエージェントやツールの用途や特定の進め方を強制しません。進め方は個別ルールで自由に決めます。

`AGENTS.cos.md` の任意例（内容は自由です）：

```markdown
# 個別ルール（共通）

- 着手前に対象・成果・完了条件を確認し、判断を変える曖昧さだけを尋ねる。
- 委任時は Goal・Context・Constraints・Done when を伝え、返却を完了条件と照合する。
- 返答は日本語で簡潔に、結論から書く。
```

## 4. 起動：`cos` / `cos start`

```sh
cos                         # カレントディレクトリに応じて全体用またはプロジェクト用を起動
cos start --global          # 全体用（~/COS/）を起動
cos start --project <slug>  # プロジェクト用（~/COS/projects/<slug>/）を起動
cos start --agent codex     # 起動するエージェントをこの回だけ指定
cos start --print           # 起動や配置を行わず、起動コマンドと渡される指示内容だけを確認
```

- `cos start` はルールと記憶入口（hook・MCP）を配置し、最初の指示を作り、**いまのターミナル**でエージェントを起動します。起動先を選ぶ設定やオプション（旧 `--host`・`--worktree`・`--new`）はありません。
- Orca・herdr などで使うときは、タブ・ペインを開いてその中で `cos start` を実行します。`cos` は Orca・herdr を制御しません。タブ名を付けたい場合は、任意で個別ルール（`AGENTS.cos.md`）や利用者のスクリプトで行います。
- herdr の操作条件と Orca との委任方法の違いは [herdr での COS 利用](herdr-operation.md) を参照してください。
- 同じ範囲（全体、または同じプロジェクト）の `cos start` は同時に 1 つだけです。起動中にもう一度実行すると、何も配置・記録せずに範囲ロック使用中と表示して終了コード 3 で止まります（全体と各プロジェクト、別のプロジェクト同士は並行して起動できます）。ロックは `~/.cos/state/locks/` にあり、エージェントが終了すれば（異常終了でも）自動で解放されるため手で消す必要はありません。`cos status` では起動中の範囲が通常起動時は「稼働中（pid=… agent=…、情報は参考）」、その他のロック保持中は「範囲ロック使用中（起動または登録操作）」と表示されます。
- `cos start` が起動できるエージェントは `claude`・`codex`・`pi`・`antigravity` です。`hermes` を指定すると「hermes は cos start 非対応（対応: codex, claude, pi, antigravity）」と表示して終了コード 2 で止まります（Hermes の会話ログは `cos chat sync` で引き続き取り込めます）。
- Antigravity は `cos start --agent antigravity`（または設定の agent）で `agy` を起動します。記憶入口は作業場所の `.agents/plugins/cos-memory/` に置かれ、`~/.gemini/` の個人設定は変更しません。初回は Antigravity が作業フォルダの信頼と `cos-memory` MCP ツールの許可を確認します。
- 以前の設定に `host`（`[default]`・`[projects.<slug>]`）や `[orca]` テーブル（`stale_tab` など）が残っていると、設定誤り（終了コード 2）として消すべきキーを表示します。該当の行・テーブルを `~/.cos/config.toml` から削除してください。
- 開いたチャットに依頼を書くと、オーケストレーターが依頼を整理して作業担当へ委任し、返却を照合して報告します（整理の型は個別ルールで任意に指定できます。例：Goal・Context・Constraints・Done when）。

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
