# `cos project`・`cos task` 基本設計と JSON 契約

> **位置づけ**：`cos project`・`cos task` の仕様の正本（コア機能 9・10）と ホスト連携層へ渡す JSON 契約
> 出典：2026-12-09 オーナー承認の設計「COS プロジェクト・タスク操作のコア化と Herdr App 連携」と未決事項 24 件の決定（すべて推奨どおり）
> 実装の状態：Phase 1 で実装済み：`cos project new|list|show`・`cos task new|list|show`・`cos task start --role lead`・`cos task new --no-worktree`・`cos start --print --json`
> Phase 2・3 で実装予定：`cos task start` の `lead` 以外の役割・`cos task resume|update|done|clean`・`--retry-of`・`cos task update --worktree`・`cos status --json`（各コマンドの Phase は 3 章）

**プロジェクトとタスクの作成・worktree・起動・状態記録は `cos` のコアが決定的に行い Herdr App などの画面操作は連携層が コアの `--json` だけを使って行う**

- 要件の正本：[製品要件](../requirements.md)・[COS コマンド要件](cos-command-requirements.md)
- `cos start` などの既存機能：[COS コマンド基本設計](cos-command-basic-design.md)
- 利用手順：[セットアップと利用](cos-orchestrator-setup.md)
- Herdr App での使い方：cos-herdr-app の [Herdr App での COS 利用](https://github.com/k1kk1/cos-herdr-app/blob/main/docs/operation.md)・図解 [cos と Herdr App 連携](https://github.com/k1kk1/cos-herdr-app/blob/main/docs/guide.html)

## 1. 責務の分担

**依存は連携層 → コアの一方向 コアはホストを知らない**

リポジトリはコアと Herdr App 連携層で分ける

- コア：chief-of-staff（このリポジトリ） `cos` 本体・本書を含む仕様の正本・JSON 契約
- Herdr App 連携層：[cos-herdr-app](https://github.com/k1kk1/cos-herdr-app) CLI `herdr-cos`・Mod・Herdr App での運用文書（`docs/operation.md`）と図解（`docs/guide.html`）
- 連携層は本書 4 章の JSON 契約だけに頼り 頼る項目の控えを cos-herdr-app の `docs/cos-json-contract.md` に置く
- コマンド・JSON 契約・タスクの運用を変えたら cos-herdr-app の文書も合わせて更新する

| 区分 | 置き場所 | 受け持つもの |
| --- | --- | --- |
| コア | chief-of-staff の `cos project`・`cos task`・`cos start` | 作業場所・`project.md`・タスク記録・worktree・起動・ロック・状態の記録・JSON 契約 |
| 連携層 | cos-herdr-app の `herdr-cos`（CLI と Mod） | Herdr App のスペース・タブ・ペインの作成と命名・ライブ状態の読み取り・コアの記録との突き合わせ・モデルの選び方（`routing.toml`）・委任の手順 |
| ルール・スキル | 個別ルール `AGENTS.md`・スキル | 依頼の整理・委任の判断・返却の照合（コードで強制しない） |

コアの決まり

- ホストに問い合わせない
- ホストの画面を変えない
- 連携層の判断を待たずに ロック・競合・削除可否を自分で決める
- 連携層はコアの内部モジュールを import せず `cos ... --json` の出力と終了コードだけを使う
- 連携層はコアの判断（ロック・競合・削除可否）を上書きしない

ホストの対応状況

- Herdr App：連携層 `herdr-cos` で対応（cos-herdr-app）
- Orca：連携層は未対応（本設計の対象外） `cos start` と `cos task` の `--no-worktree` は Orca のタブ・ペインの中でも使える
- TUI の `herdr`・素の端末：連携層は未対応 `cos task` は端末から直接使える

## 2. 配置

```
~/COS/projects/<slug>/
  project.md                 登録（- ルート: は repos/<主リポジトリ> を推奨）
  AGENTS.md                  個別ルール
  AGENTS.project.md          製品ルールへのリンク
  AGENTS.common.md           製品ルールへのリンク
  repos/<repo>/              管理用 checkout（worktree の元 cos は checkout を変えない）
  tasks/<task>/
    task.json                タスクのメタデータ（cos が書く 人は読むだけ）
    brief.md                 依頼（任意 形式は個別ルール）
    report.md                返却（任意）
    repos/<repo>/            git worktree（cos task new が作る）
~/COS/tasks/<task>/          全体用タスク（worktree は作らない）
~/.cos/state/locks/            COS_MEMORY_HOME があればその下の state/locks/
  global.lock                既存（全体用オーケストレーター）
  project-<slug>.lock        既存（プロジェクト用オーケストレーター）
  task-<slug>--<task>.lock         リードのロック
  task-<slug>--<task>.meta.lock    task.json 更新のロック
  task-_global--<task>.lock        全体用タスクのリード
  task-_global--<task>.meta.lock   全体用タスクの task.json 更新
  memory-toml.lock           memory.toml 追記のロック
```

名前の規則

- slug：既存どおり `[a-z0-9][a-z0-9._-]{0,63}`
- タスク ID：`[a-z0-9]+(-[a-z0-9]+)*` で 64 文字以内（連続したハイフンを持たないため `<slug>--<task>` を右端の `--` で一意に分けられる）
- 全体用の `_global`：slug は `_` で始まらないためプロジェクトと重ならない
- 役割名：`[a-z][a-z0-9-]{0,31}` `lead` は予約

worktree の決まり

- 既定の場所：`tasks/<task>/repos/<repo>/`
- 元にできるリポジトリ：作業場所の `repos/` 直下の Git リポジトリだけ（実パスが `repos/` の外を指すものは不可）
- `~/src` などの `.git/worktrees` に書き込まない
- 既定のブランチ名：`task/<task>`
- `repos/<repo>` 自体の checkout とブランチを変えない（`git worktree add` だけを使う）
- 主リポジトリ：`project.md` の `- ルート:` が `repos/` 直下を指すときのそのリポジトリ

旧タスクと既存の記録

- `task.json` のない `tasks/<task>/`（旧 `~/COS/tasks/<slug>/` を含む）は移動・変換しない
- `cos task list` は旧タスクを `legacy: true` として表示だけする（取り込みコマンドは持たない）
- `context/` は作らない

## 3. コマンド

**すべて `--json` を持ち 人向けの表示は `--json` なしのときだけ出す**

| コマンド | Phase | 出力（`--json`） |
| --- | --- | --- |
| `cos project new <slug>` | 1 | `cos.project/1` |
| `cos project list` | 1 | `cos.project-list/1` |
| `cos project show <slug>` | 1 | `cos.project/1` |
| `cos task new [<task>]` | 1 | `cos.task/1` |
| `cos task list` | 1 | `cos.task-list/1` |
| `cos task show <task>` | 1 | `cos.task/1` |
| `cos task start <task> --role lead` | 1 | `--print --json` のとき `cos.launch-plan/1` |
| `cos task start <task> --role <役割>` | 2（Phase 1 では `lead` 以外は `usage`（2）） | 同上 |
| `cos task resume <task>` | 2 | 同上 |
| `cos task update <task>` | 2 | `cos.task/1` |
| `cos task done <task>` | 2 | `cos.task/1` |
| `cos task clean <task>` | 3 | `cos.clean-plan/1` |
| `cos task start --retry-of`・`retry_chain` | 3 | — |
| `cos task new --no-worktree` | 1 | `cos.task/1` |
| `cos task update --worktree` | 3 | — |
| `cos start --print --json` | 1 | `cos.launch-plan/1` |
| `cos status --json` | 2 | 形は Phase 2 で本書に追記 |

対象の決め方（`cos task` 共通）

- `--project <slug>`：そのプロジェクトのタスク
- `--global`：全体用タスク（`~/COS/tasks/`）
- どちらもないとき：`cos start` と同じカレントディレクトリの判定（`~/COS/projects/<slug>/` 配下・登録ルート・その worktree ならそのプロジェクト それ以外は全体用）
- `--project` と `--global` の併用：`usage`（2）

### 3.1 `cos project new <slug>`

引数

- `--name <名前>`：`project.md` の見出し（省略時は slug）
- `--root <path>`：対象ルート
- `--clone <url>`：`repos/<name>` へ clone し そこをルートにする（`<name>` は URL の末尾から `.git` を除いたもの）
- `--memory`：`memory.toml` へ `[[projects]]` を追記する
- `--root` と `--clone` の併用：`usage`（2）

動作

1. `~/COS/projects/<slug>/`・`repos/`・`tasks/` を作る（あれば何もしない）
2. 製品ルールのリンクと個別ルール `AGENTS.md` の雛形を `cos start` と同じ規則で配置する（個別ルールの内容は上書きしない）
3. `--clone` のとき `git clone <url> repos/<name>` を実行する
4. `project.md` がなければ `O_EXCL` で作る（`# <名前>` と `- ルート: <path>`）
5. `--memory` のとき `memory.toml` へ追記する（3.1 の `memory.toml` の項）

冪等性と競合

- `project.md` があれば内容を変えない
- 同じ内容の再実行：何も変えず `created: false`
- 既存の `project.md` のルートと `--root`・`--clone` が異なる：`conflict`（4）で何も変えない
- `repos/<name>` があり ルートがそこを指していない：`conflict`（4）
- clone の失敗：`io`（1）作成済みのフォルダは残す

`memory.toml`

- `--memory` のときだけ書く（原本主義を既定で守る）
- 追記する内容：`id = "<slug>"`・`paths = ["<作業場所の絶対パス>"]`（`~` を使わない）・`scope = "project"`
- 同じ `id` があれば何もしない
- 別の `id` が同じ path を持つ：`conflict`（4）
- `memory.toml` がない：`usage`（2）原本を作るよう `hint` に示す
- 書く前に原本を `<データディレクトリ>/backups/memory.toml.<YYYYMMDDTHHMMSS>` へ控える（データディレクトリは `COS_MEMORY_HOME` 無ければ `COS_HOME` 既定 `~/.cos`）
- `memory-toml.lock` を取り 読み直してから一時ファイルからの `rename` で書く
- `--memory` なし：追記すべき `[[projects]]` を人向け表示と `memory_snippet` に出す

### 3.2 `cos project list`・`cos project show <slug>`

- 読み取りのみ
- `list`：`~/COS/projects/` 直下の実ディレクトリのうち `project.md` のあるもの 読めない登録は `problems` に入れて続行
- `show`：未登録は `not_found`（2）
- オーケストレーターの稼働：`project-<slug>.lock` を待たずに試して判定 `pid`・`agent`・`started_at` は `cos start` の記録から取る参考情報
- `memory_id`：`memory.toml` の `[[projects]]` のうち作業場所を path に含むもの（最長一致）の `id` なければ `null`
- `tasks`：`task.json` の `status` ごとの件数と `legacy` の件数

### 3.3 `cos task new [<task>]`

引数

- `--project <slug>`・`--global`：対象（3 章の対象の決め方）
- `--title <題名>`：題名
- `--repo <name>`：worktree を作るリポジトリ（`repos/<name>` 複数可 省略時は主リポジトリ 1 つ）
- `--base <ref>`：分岐元（省略時は `repos/<repo>` の `HEAD`）
- `--branch <name>`：ブランチ名（省略時は `task/<task>`）
- `--no-worktree`：worktree を作らない
- `--brief <file>`：依頼ファイル

タスク ID

- 指定があればそれを使う
- 省略時は `--title` の ASCII 英数字を小文字にしてハイフンでつなぎ `-<YYYYMMDD>`（ローカル日付）を付ける
- 作れないとき（`--title` がない・英数字がない）：`usage`（2）

動作

1. 対象とタスク ID を検証する
2. メタデータロックを取る
3. `tasks/<task>/` と `task.json`（`status: planned`・`events` に `created`）を作る
4. `--brief` のとき内容を `brief.md` へ複写する
5. 作る予定の worktree を先に `state: failed`・`error: "未作成"` として `task.json` に記録する（途中で落ちても再実行で作る）
6. リポジトリごとに `git -C repos/<repo> worktree add -b <branch> <path> <base>` を実行し 成功したものを `state: present` にして `error` を消し `base` は解決したコミットで記録する
7. 結果を `task.json` に書き ロックを放す

全体用タスク

- worktree を作らない
- `--repo`・`--base`・`--branch` の指定：`usage`（2）

主リポジトリがないとき

- `--repo` も `--no-worktree` もない：`usage`（2）`hint` に `--repo` か `--no-worktree` を示す
- 既定で worktree なしに切り替えない

冪等性と競合

- `task.json` があり 引数（対象・`--repo`・`--base`・`--branch`・`--no-worktree`・`--title`）が一致：既存を返し `created: false` `state` が `failed` の worktree だけ作る
- 再実行の `--repo` は記録済みのリポジトリの並びと完全に一致する必要がある（一部だけ・追加はどちらも食い違い）
- 引数の食い違い：`conflict`（4）で何も変えない
- `tasks/<task>/` があり `task.json` がない（旧タスク）：`conflict`（4）
- 既存の `brief.md` と `--brief` の内容が異なる：`conflict`（4）
- worktree の場所にパスが既にある・ブランチが既にある（他で使われている）：`conflict`（4）
- 連携層は競合のとき自動で番号を付けない

途中の失敗

- 作成済みの worktree とフォルダは残し 失敗分は `state: failed` のまま `error` に理由を記録する
- パス・ブランチが既に使われている：`conflict`（4）
- それ以外の Git の失敗：`io`（1）
- どちらも `cos.error/1` に記録済みの `task` を含める

### 3.4 `cos task list`・`cos task show <task>`

- 読み取りのみ
- `list`：`--status <状態>` で絞り込める 旧タスクは `{"id", "project", "path", "legacy": true}` だけを返す（`project` は全体用では `null` 全プロジェクトの一覧で区別するため）
- `show`：未作成は `not_found`（2）旧タスクは `conflict`（4）
- リードの稼働：リードのロックを待たずに試して `lead_running` と `task.lead` に入れる（表示時に計算し `task.json` には書かない）
- `task.lead`：`{"running", "pid", "agent", "started_at"}` 稼働していなければ `running: false` で他は `null`

### 3.5 `cos task start <task>`・`cos task resume <task>`

引数

- `--role lead|<役割>`：既定 `lead`
- `--agent`・`--model`・`--effort`：起動するエージェント（4 種 `cos start` と同じ）
- `--prompt-file <file>`：最初の指示に足す内容
- `--retry-of <セッション ID>`：再試行の元（Phase 3）
- `--print`：起動・ロック・記録をせず起動内容だけを出す（`--json` で `cos.launch-plan/1`）

エージェントの決め方

- `--agent` > `config.toml` の `[projects.<slug>] agent` > `[default] agent`
- モデル・effort は `--model`・`--effort` > `[agents.<agent>]`
- `config.toml` はホストなしで起動するときの既定 連携層は常に `--agent`・`--model` を明示する
- `hermes` など非対応：`unsupported_agent`（2）

作業フォルダ

- `state: present` の worktree が 1 つ：その worktree
- 0 個または複数：タスクフォルダ
- コアがこのフォルダへ移ってから起動する（連携層は作業フォルダを渡さない）

動作（`lead`）

1. 引数・エージェント・状態を検証する（`done`・`abandoned`・`cleaned` は `conflict`（4））
2. リードのロックを `flock`（最大 2 秒待ち・`O_CLOEXEC`）で取る 取れなければ何も記録せず `locked`（3）
3. メタデータロックのもとで `sessions[]` にセッションを足し `planned`・`waiting` なら `active` へ移し `events` に記録する
4. 最初の指示を作り エージェントを子プロセスとして前面で動かす
5. 終了したらメタデータロックのもとで `ended_at`・`exit` を記録する
6. リードのロックを放す

動作（`lead` 以外の役割）

- ロックを取らない（同じ役割の稼働中ワーカーを重ねないのは連携層の受け持ち）
- それ以外は `lead` と同じ

最初の指示に入れるもの

- タスク ID・役割・タスクフォルダの場所
- `brief.md` の内容（あれば）
- `--prompt-file` の内容（あれば）
- 返却先 `report.md`
- `cos task update` の使い方（Phase 2 `cos task update` の実装と合わせて入れる）

配置しないもの

- ルールと記憶入口（hook・MCP）は配置しない（作業場所の配置は `cos start` の受け持ち worktree での記憶は `cos hook` の `cwd` 解決で使う）

終了コード

- エージェントが 0 で終了：0
- エージェントが 0 以外で終了：1（`exit` に元の値を記録）
- 起動に対応しないエージェント：`unsupported_agent`（2）
- エージェント CLI を起動できない（実行ファイルがないなど）：`io`（1）

`resume`

- `status` を `active` に戻し `start` と同じ手順で起動する（`planned`・`active`・`waiting` から）
- 同じ役割の直前のセッションに `conversation_id` があれば各 CLI の再開引数を使う なければ新しく起動し 最初の指示に再開であることを入れる

`host_env`

- `HC_TERMINAL_ID`・`HERDR_PANE_ID`・`ORCA_AGENT_SESSION_ID` のうち設定されているものを値のまま記録する
- コアはこの値で動作を変えない

`--retry-of`

- 指定したセッションが `sessions[]` にない：`not_found`（2）
- `retry_of` に記録するだけ 次のエージェントの選択と連鎖の上限（3 回）は連携層とルールが決める
- `cos task show` は各セッションの `retry_chain`（元をたどった長さ）を返す

### 3.6 `cos task update <task>`

引数

- `--status <状態>`：`active`・`waiting`・`abandoned` のいずれか
- `--note <文>`：`progress.note` を置き換え `events` に記録
- `--progress <n>/<m>`：`0 <= n <= m` の整数
- `--report <file>`：返却ファイルの場所を `report` に記録（タスクフォルダ内なら相対パス 外なら絶対パス 複写はしない）
- `--worktree <path>`：外部の worktree を記録だけ足す（Phase 3）

決まり

- 同じ値の再実行は変化なし
- 不正な状態遷移・値：`usage`（2）
- `done` は `cos task done` `cleaned` は `cos task clean` だけが書く

### 3.7 `cos task done <task>`

- `--report <file>`・`--note <文>`：`update` と同じ
- `active`・`waiting` から `done` へ移す 何も削除しない（`planned` は `active` を経る）
- 完了済み：何もせず 0
- リードが稼働中（ロック使用中）：`conflict`（4）
- `--force`：稼働中でも記録だけ `done` にする

### 3.8 `cos task clean <task>`

**削除を伴う唯一のコマンド 既定は計画の表示だけで `--yes` が承認の手段**

引数

- `--yes`：計画を実行する
- `--keep-branch`：ブランチを消さない
- `--force`：未コミット変更・未マージのコミットがある worktree も消す

計画の判定（`state: present` の worktree ごと）

- `dirty`：`git status --porcelain` が空でない（追跡外のファイルを含む）
- `unmerged_commits`：ブランチのコミットのうち `repos/<repo>` の `HEAD` から到達できない数
- `blocked_by`：`dirty`・`unmerged`・`running`（リードのロック使用中）・`status`（`done` でない）

動作

- `--yes` なし：計画だけを返して 0（何も消さない）
- `--yes` で `blocked_by` がある：何も消さず `dirty` または `conflict`（4）
- `--yes --force`：`dirty`・`unmerged` を無視する `running`・`status` は無視しない
- `git worktree remove` で worktree を消し `state: removed` と記録する
- ブランチは `repos/<repo>` の `HEAD` から全コミットに到達できるときだけ `git branch -d` で消す（`--force` でも未マージのブランチは消さない）
- すべての worktree が `removed` になったら `cleaned` へ移す
- 削除済み：何もせず 0
- `repos/<repo>`・タスクフォルダ・`task.json`・会話ログと知識は消さない

## 4. JSON 契約

**`--json` は stdout に 1 つの JSON オブジェクト（UTF-8・末尾改行）だけを出し 失敗時も同じ封筒の形で返す**

共通の決まり

- 注意や進行の表示は stderr に出す
- `schema` の末尾の数字は互換性を壊す変更でだけ上げる
- 連携層は知らない `schema` を受けたら止まる
- 連携層は知らないフィールドを無視する（フィールドの追加は互換性を壊さない）
- パスは `cos.project/1` の `project.workspace`・`root` と `repos[].path` だけ絶対パス `task.json` 由来のパスは作業場所からの相対
- 日時は ISO 8601 のタイムゾーン付き
- `--json` なしの人向け表示は契約に含めない

### 4.1 封筒

成功

```json
{"schema": "cos.task/1", "ok": true, "created": true, "task": {"...": "4.3 の task.json と同じ形"}}
```

失敗

```json
{"schema": "cos.error/1", "ok": false, "error": {"code": "conflict", "message": "…", "hint": "…"}, "exit": 4}
```

`error.code` と終了コード

| `error.code` | 終了コード | 意味 |
| --- | --- | --- |
| `usage` | 2 | 引数・設定の誤り・不正な状態遷移 |
| `not_found` | 2 | 未登録のプロジェクト・未作成のタスク・存在しないセッション |
| `unsupported_agent` | 2 | 起動に対応しないエージェント |
| `locked` | 3 | ロック使用中 |
| `conflict` | 4 | 既存の状態との競合 |
| `dirty` | 4 | 未コミット変更・未マージのコミットによる削除の拒否 |
| `io` | 1 | 実行時の失敗（Git・ファイル） |

- `hint` は省略できる
- 途中の失敗で記録が残ったときは `task` を足す（3.3）

### 4.2 schema ごとのフィールド

`cos.project/1`

```json
{"schema": "cos.project/1", "ok": true, "created": false,
 "project": {"slug": "chief-of-staff", "name": "Chief of Staff",
   "workspace": "/Users/u/COS/projects/chief-of-staff",
   "root": "/Users/u/COS/projects/chief-of-staff/repos/chief-of-staff",
   "repos": [{"name": "chief-of-staff", "path": "/Users/u/COS/projects/chief-of-staff/repos/chief-of-staff"}],
   "memory_id": "chief-of-staff",
   "orchestrator": {"running": true, "pid": 4242, "agent": "claude", "started_at": "2026-12-09T09:00:00+09:00"},
   "tasks": {"planned": 0, "active": 1, "waiting": 0, "done": 3, "abandoned": 0, "cleaned": 2, "legacy": 12}},
 "memory_snippet": null}
```

- `created`：`project new` のときだけ
- `root`：`project.md` にルートがなければ `null`
- `orchestrator`：稼働していなければ `{"running": false, "pid": null, "agent": null, "started_at": null}`
- `memory_snippet`：`project new` で `--memory` なし かつ未登録のときの追記例（TOML の文字列）それ以外は `null`

`cos.project-list/1`

```json
{"schema": "cos.project-list/1", "ok": true,
 "projects": [{"slug": "…", "name": "…", "workspace": "…", "root": "…", "memory_id": "…", "orchestrator": {"running": false}, "tasks": {"…": 0}}],
 "problems": [{"path": "…", "message": "…"}]}
```

`cos.task/1`

```json
{"schema": "cos.task/1", "ok": true, "created": false, "lead_running": true,
 "task": {"...": "task.json 全体", "lead": {"running": true, "pid": 5151, "agent": "claude", "started_at": "…"}}}
```

- `created`：`task new` のときだけ
- `lead_running`：`show`・`update`・`done` で返す
- `task.lead`：`show` で返す 表示時に計算し `task.json` には書かない
- `task.sessions[].retry_chain`：`show` のときだけ計算して足す（Phase 3）

`cos.task-list/1`

```json
{"schema": "cos.task-list/1", "ok": true,
 "tasks": [{"id": "…", "scope": "project", "project": "…", "title": "…", "status": "active",
   "progress": {"done": 2, "total": 5, "note": "…"}, "updated_at": "…", "lead_running": true,
   "lead": {"running": true, "pid": 5151, "agent": "claude", "started_at": "…"}, "legacy": false},
   {"id": "old-task", "project": "chief-of-staff", "path": "tasks/old-task", "legacy": true}]}
```

`cos.launch-plan/1`

```json
{"schema": "cos.launch-plan/1", "ok": true,
 "argv": ["claude", "…"], "cwd": "/Users/u/COS/projects/chief-of-staff/tasks/t/repos/chief-of-staff",
 "env": {"…": "追加する分だけ"}, "prompt": "最初の指示",
 "lock": "task-chief-of-staff--t.lock",
 "record": {"id": "s2", "role": "lead", "agent": "claude", "model": null}}
```

- `cos start --print --json` では `lock` は `global.lock` または `project-<slug>.lock` `record` は `~/.cos/state/launches/` に書く予定の内容
- `lead` 以外の役割では `lock` は `null`

`cos.clean-plan/1`

```json
{"schema": "cos.clean-plan/1", "ok": true, "executed": false,
 "worktrees": [{"repo": "chief-of-staff", "path": "tasks/t/repos/chief-of-staff", "branch": "task/t",
   "dirty": false, "unmerged_commits": 0, "action": "remove"}],
 "branches": [{"repo": "chief-of-staff", "branch": "task/t", "action": "delete"}],
 "blocked_by": []}
```

- `action`（worktree）：`remove`・`keep`・`already_removed`
- `action`（ブランチ）：`delete`・`keep`
- `blocked_by`：`{"kind": "dirty|unmerged|running|status", "repo": "…"}` の配列
- `executed`：`--yes` で実行したとき `true`

### 4.3 `task.json`

```json
{
  "schema": "cos.task/1",
  "id": "herdr-commands-20261209",
  "scope": "project",
  "project": "chief-of-staff",
  "title": "herdr 連携の設計",
  "status": "active",
  "created_at": "2026-12-09T11:00:00+09:00",
  "updated_at": "2026-12-09T12:10:00+09:00",
  "progress": {"done": 2, "total": 5, "note": "設計書の草案を作成中"},
  "worktrees": [
    {"repo": "chief-of-staff", "source": "repos/chief-of-staff", "path": "tasks/herdr-commands-20261209/repos/chief-of-staff",
     "branch": "task/herdr-commands-20261209", "base": "959fdae", "state": "present", "error": null}
  ],
  "sessions": [
    {"id": "s1", "role": "lead", "parent": null, "agent": "claude", "model": null,
     "cwd": "tasks/herdr-commands-20261209/repos/chief-of-staff",
     "started_at": "…", "ended_at": null, "exit": null, "retry_of": null,
     "conversation_id": null, "host_env": {"HC_TERMINAL_ID": "t7"}}
  ],
  "report": "report.md",
  "events": [{"at": "…", "kind": "status", "from": "planned", "to": "active", "by": "cos task start"}]
}
```

フィールド

- `scope`：`project`・`global`（`global` のとき `project` は `null` `worktrees` は空）
- `progress`：`total` が未設定なら `done`・`total` は `null`
- `worktrees[].state`：`present`・`failed`（未作成または作成に失敗 再実行で作る）・`removed`（`cos task clean` 後）
- `worktrees[].error`：`failed` の理由（作成前は `"未作成"`） それ以外は `null`
- `worktrees[].base`：解決したコミット
- `sessions[].id`：`s1` からの連番
- `sessions[].parent`：起動元のセッション ID（分かるときだけ）
- `sessions[].exit`：エージェントの終了コード 終了前と不明は `null`
- `sessions[].conversation_id`：取得できた場合だけ（取得方法は未検証）
- `report`：未設定は `null`
- `events`：追記だけ 200 件を超えたら古いものから落とす
- パス：作業場所（プロジェクト用は `~/COS/projects/<slug>/` 全体用は `~/COS/`）からの相対 作業場所の移動に耐える

状態と遷移

| 状態 | 意味 |
| --- | --- |
| `planned` | 作成済み 未起動 |
| `active` | 進行中 |
| `waiting` | オーナーや他者の判断待ち |
| `done` | 完了の記録済み |
| `abandoned` | 中止 |
| `cleaned` | worktree の片付け済み |

```mermaid
stateDiagram-v2
  [*] --> planned: cos task new
  planned --> active: start / resume / update
  active --> waiting: update
  waiting --> active: start / resume / update
  active --> done: done
  waiting --> done: done
  done --> cleaned: clean --yes
  planned --> abandoned: update
  active --> abandoned: update
  waiting --> abandoned: update
  done --> abandoned: update
  cleaned --> abandoned: update
```

- `abandoned` からはどこへも移らない（`abandoned` へは任意の状態から移れる）

## 5. 書き込みとロック

**ロックで二重起動を防ぐのはオーケストレーターとタスクのリードだけ `task.json` の更新は短いメタデータロックのもとで行う**

| ロック | 取るコマンド | 保持する間 | 取れないとき |
| --- | --- | --- | --- |
| `global.lock`・`project-<slug>.lock` | `cos start`（既存） | エージェントの終了と記録の確定まで | `locked`（3） |
| `task-<slug>--<task>.lock` | `cos task start --role lead`・`cos task resume --role lead` | 記録の前から エージェントの終了と記録の確定まで | 何も記録せず `locked`（3） |
| `task-<slug>--<task>.meta.lock` | `task.json` を書くすべてのコマンド | 読み直し → 書き込みの間だけ | 最大 2 秒待って `locked`（3） |
| `memory-toml.lock` | `cos project new --memory` | 読み直し → 書き込みの間だけ | 最大 2 秒待って `locked`（3） |

- すべて `<データディレクトリ>/state/locks/`（`COS_MEMORY_HOME` 無ければ `COS_HOME` 既定 `~/.cos`）の `flock` で 異常終了では OS が解放する
- ロックの fd は子プロセスへ継承させない（`O_CLOEXEC`）
- `--print` と読み取りのコマンドはロックを取らず 稼働の判定はロックを待たずに試す
- ワーカー（`lead` 以外）にロックはない
- 書き込みはすべて同じフォルダの一時ファイルからの `rename`
- `task.json` の権限は `0600`
- 書き込む前に 作業場所 → `projects/<slug>` → `tasks` → `<task>` → `repos` の各段が実ディレクトリ（シンボリックリンクでない）で作業場所の中に収まることを確かめる 満たさなければ何も書かない
- `project.md` は `O_EXCL` で作り 既存を上書きしない
- オーケストレーターのロックとタスクのロックは互いに独立（オーケストレーターの稼働中にタスクを起動できる）

## 6. 終了コード

| コード | `cos project`・`cos task` での意味 |
| --- | --- |
| 0 | 成功（冪等な再実行と計画の表示を含む） |
| 1 | 実行時の失敗（Git・ファイル）・エージェントの 0 以外の終了 |
| 2 | 引数・設定の誤り・未登録・未作成・非対応エージェント・不正な状態遷移 |
| 3 | ロック使用中 |
| 4 | 既存の状態との競合・削除の拒否 |

- 0〜3 は既存コマンドと同じ意味
- 4 は `cos learn` では日次上限・利用上限の到達を表す（コマンドごとに意味が異なる 連携層は `cos.error/1` の `error.code` で区別する）

## 7. `memory.toml` と COS Memory

- `tasks/<task>/repos/<repo>/` は作業場所の配下なので 作業場所が `[[projects]]` の `paths` にあれば追加の登録なしで同じ project scope に入る（path 最長一致）
- `git common-dir` による一致も `repos/<repo>` を指すため同じ project に解決する
- `cos task new` は `memory.toml` を書き換えない
- worktree の削除後も会話ログと知識は残る

## 8. ルールの混入への注意

- タスクの worktree は作業場所の配下に入るため 上位フォルダの `AGENTS.md` を読むエージェントではオーケストレーター用の個別ルールが混ざるおそれがある
- Codex は Git ルート（worktree の先頭）から読むため影響しない Antigravity の `.agents/` 探索も Git ルートで止まる
- Claude Code は上位の `CLAUDE.md` を読むが 作業場所には `CLAUDE.md` を置かない
- Pi の上位探索の有無は未検証（Phase 1 の完了条件で確認する）

## 9. 段階計画と完了条件

Phase 1：プロジェクト作成とタスク作成

- コア：`cos project new|list|show`・`cos task new|list|show`（`--no-worktree` を含む）・最小の `cos task start --role lead`（作業フォルダへの移動・最初の指示・リードのロック・セッションの記録）・`cos start --print --json`
- 連携層：`herdr-cos project new|open`・`herdr-cos task new|open`（リードは `tab.new` で起動）・Mod のパレットに 4 操作

Phase 1 の完了条件

1. `./check.sh` が通る（新規の単体テストを含む）
2. 一時ディレクトリの `COS_HOME`・`COS_WORKSPACE` と一時 Git リポジトリで次を自動テストで確認する
   - `cos project new` の 2 回目の実行で何も変わらない
   - 既存の `project.md` を上書きしない
   - `cos task new` が `tasks/<task>/repos/<repo>` に worktree と `task/<task>` ブランチを作る
   - 同じ引数の再実行で worktree を作り直さず 引数の食い違いで終了コード 4
   - worktree 作成の途中失敗で作成済みのものを消さず 失敗した worktree を `state: failed` と記録する
   - 同じタスクの `cos task start --role lead` の二重起動が終了コード 3 で止まる
   - `repos/<repo>` の checkout とブランチが変わらない
   - `--json` の出力が 4 章の形に合う
3. `herdr-cos` の単体テストが通る（cos-herdr-app）
4. Herdr App での実機確認（本番スペースに影響しない名前で）
5. Pi が上位フォルダの `AGENTS.md` を読むかの確認結果の記録
6. 本番 `~/.cos`・`memory.toml` が変わっていないことの確認

Phase 2：起動・状態・ワーカー

- `cos task start` の役割つき起動と `cos task resume|update|done`
- `cos status --json`
- 連携層：`herdr-cos worker start`・`herdr-cos status`・`routing.toml`
- 会話 ID の取得方法の検証
- 完了条件：リードとワーカー 2 つが 1 つのタブで動き `herdr-cos status` に状態が出る 同じタスクのリードの二重起動が終了コード 3 で止まる

Phase 3：片付けと切り替え

- `cos task clean`
- `--retry-of` の記録と `retry_chain`
- `cos task update --worktree`（Orca 併用 `--no-worktree` は Phase 1 で提供済み）
- 完了条件：未コミット変更・未マージのコミット・稼働中セッションがあると何も消さずに止まる 削除はオーナー承認後のみ

## 10. 未検証事項

- Pi が上位フォルダの `AGENTS.md` を読むか
- タスクのセッションの会話 ID の取得方法
- `cos task start` がエージェントを子プロセスとして包んだときに Herdr App がエージェントと状態を認識するか
- 実エージェントでの hook・MCP の動作（既存の未検証事項のまま）
