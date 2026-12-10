# `cos project`・`cos task` 基本設計と JSON 契約

> **位置づけ**：`cos project`・`cos task` の仕様の正本（コア機能 9・10）と ホスト連携層へ渡す JSON 契約
> 出典：2026-12-09 オーナー承認の設計「COS プロジェクト・タスク操作のコア化と Herdr App 連携」と未決事項 24 件の決定（すべて推奨どおり）
> 実装の状態：Phase 1 で実装済み：`cos project new|list|show`・`cos task new|list|show`・`cos task start --role lead`・`cos task new --no-worktree`・`cos start --print --json`
> Phase 2 で実装済み：`cos task start --role <役割>`・`--parent`・`--retry-of`・`cos task resume|update|done`・セッションのロック・タスクのセッションのルールの除外（8 章）
> Phase 3 で実装済み：`cos task clean`・中断の記録・`done`・`cleaned` からの `resume`・セッションごとの報告と担当の依頼
> 実装予定：`cos status --json`（Phase 2）・`cos task update --worktree`（Phase 3）（各コマンドの Phase は 3 章）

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
    brief.md                 最初の依頼（任意 形式は個別ルール あとから書き換えない）
    briefs/<session>-<role>.md       そのセッションへの依頼の控え（--prompt-file の内容 cos が書く）
    reports/<session>-<role>-<n>.md  報告（書くたびに新しいファイル セッションが書く）
    worktrees/<repo>/        git worktree（cos task new が作る）
~/COS/tasks/<task>/          全体用タスク（worktree は作らない）
~/.cos/state/locks/            COS_MEMORY_HOME があればその下の state/locks/
  global.lock                既存（全体用オーケストレーター）
  project-<slug>.lock        既存（プロジェクト用オーケストレーター）
  task-<slug>--<task>.lock         リードのロック
  task-<slug>--<task>.s<N>.lock    セッション s<N> のロック（役割を問わず 稼働の判定用）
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

- 既定の場所：`tasks/<task>/worktrees/<repo>/`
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
| `cos task start <task> --role <役割>` | 2 | 同上 |
| `cos task resume <task>` | 2 | 同上 |
| `cos task update <task>` | 2 | `cos.task/1` |
| `cos task done <task>` | 2 | `cos.task/1` |
| `cos task clean <task>` | 3 | `cos.clean-plan/1` |
| `cos task start --retry-of`・`retry_chain` | 2（記録と `show` の計算だけ） | — |
| `cos task new --no-worktree` | 1 | `cos.task/1` |
| `cos task update --worktree` | 3 | — |
| `cos start --print --json`・`cos start --prompt-file`・`cos start --resume` | 1・3 | `cos.launch-plan/1` |
| `cos status --json` | 2 | 形は Phase 2 で本書に追記 |

対象の決め方（`cos task` 共通）

- `--project <slug>`：そのプロジェクトのタスク
- `--global`：全体用タスク（`~/COS/tasks/`）
- どちらもないとき：`cos start` と同じカレントディレクトリの判定（`~/COS/projects/<slug>/` 配下・登録ルート・その worktree ならそのプロジェクト それ以外は全体用）
- `show`・`update`・`done` で `<task>` を省いたとき：環境変数 `COS_TASK`（3.5 cos が起動したセッションの中）のタスク `--project`・`--global` もなければ `COS_PROJECT`（空なら全体用） `COS_TASK` もなければ `usage`（2）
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
- `show` の `task.sessions[].running`：セッションのロック（5 章）を待たずに試して計算する（`task.json` には書かない）
- `show` の `task.sessions[].interrupted`：記録を閉じずに終わったセッション（タブを閉じた・端末が落ちたなど） ロックが外れているのに `ended_at` が `null` か 中断と記録済みなら `true` 読み取りでは `task.json` を書かない
- `list`・`show` の `lead_interrupted`：いちばん新しいリードのセッションが中断しているか 状態は変えない（完了とみなさない）
- `list`・`show` の `closed_by`：`done` になったときの `--closed-by`（3.7） なければ `null`
- `show` の `task.sessions[].retry_chain`：`retry_of` を元へたどった数（再試行でなければ 0）
- `list` の項目はセッションを含まない（セッションの稼働は `show` で見る）

### 3.5 `cos task start <task>`・`cos task resume <task>`

引数

- `--role lead|<役割>`：既定 `lead`（役割名の規則は 2 章）
- `--parent <セッション ID>`：起動元のセッション `sessions[].parent` に記録する 連携層は呼び出し元の `COS_SESSION` を渡す
- `--retry-of <セッション ID>`：再試行の元 `sessions[].retry_of` に記録するだけ
- `--parent`・`--retry-of` のセッションが `sessions[]` にない：`not_found`（2）
- `--agent`・`--model`・`--effort`：起動するエージェント（4 種 `cos start` と同じ）
- `--prompt-file <file>`：このセッションへの依頼 最初の指示に入れ `briefs/<session>-<role>.md` に控えて `sessions[].brief` に記録する
- `--guide-file <file>`：最初の指示の末尾に足す手順など（複数可 順に足す） 依頼ではないので控えない 連携層が役割ごとの手順を渡すのに使う コアは中身を解釈しない
- `--new`（`resume` だけ）：会話を引き継がず 同じエージェントの新しい会話で始める（`resume` の項）
- `--print`：起動・ロック・記録をせず起動内容だけを出す（`--json` で `cos.launch-plan/1`）

エージェントの決め方

- `--agent` > （`resume` のとき）同じ役割の直前のセッションのエージェント > `config.toml` の `[projects.<slug>] agent` > `[default] agent`
- モデル・effort は `--model`・`--effort` > （`resume` で同じエージェントのとき）直前のセッションのモデル > `[agents.<agent>]`
- `config.toml` はホストなしで起動するときの既定 連携層は常に `--agent`・`--model` を明示する
- `hermes` など非対応：`unsupported_agent`（2）

作業フォルダ

- `state: present` の worktree が 1 つ：その worktree
- 0 個または複数：タスクフォルダ
- コアがこのフォルダへ移ってから起動する（連携層は作業フォルダを渡さない）

動作

1. 引数・エージェント・状態を検証する（`start` は `done`・`abandoned`・`cleaned` `resume` は `abandoned` を `conflict`（4）で断る）
2. `lead` のときリードのロックを `flock`（最大 2 秒待ち・`O_CLOEXEC`）で取る 取れなければ何も記録せず `locked`（3）
3. メタデータロックのもとで次のセッション ID（`s<最大の番号+1>`）を決め そのセッションのロックを取り `sessions[]` にセッションを足し `planned`・`waiting` なら `active` へ移し `events` に記録する
4. 最初の指示と起動引数（8.1 のルールの除外・8.2 の会話 ID）を作り 環境変数を足して エージェントを子プロセスとして前面で動かす
5. 終了したらメタデータロックのもとで `ended_at`・`exit`（codex は照合できた `conversation_id`）を記録する
6. セッションのロックとリードのロックを放す

- `lead` 以外の役割はリードのロックを取らない（同じ役割の稼働中ワーカーを重ねないのは連携層の受け持ち 同時にいくつでも起動できる）
- セッションのロックは二重起動を止めるためではなく `show` の `running` のため

起動したエージェントへ渡す環境変数

| 変数 | 値 | 使い道 |
| --- | --- | --- |
| `COS_TASK` | タスク ID | `cos task update` などを `<task>` なしで呼べる |
| `COS_PROJECT` | slug（全体用は空） | 同上 |
| `COS_SESSION` | `s<N>` | 子の `--parent` と `events[].by` |
| `COS_ROLE` | 役割名 | 連携層の命名 |
| `COS_RULES_EXCLUDE` | 除くファイルの JSON 配列（pi で除くものがあるときだけ） | 同梱の pi 拡張（8 章） |

最初の指示に入れるもの

- タスク ID・役割・起動元のセッション（`--parent` があれば）・タスクフォルダの場所・worktree
- 次に書く報告のパス（`reports/<session>-<role>-<n>.md`）と 書いたあとに実行する `cos task update --report <パス>`（リードは `--status waiting` も付ける）
- 上位フォルダの作業場所ルールはオーケストレーター用でこのセッションには当てはまらない旨の 1 行（8 章）
- 作業場所の `AGENTS.task.md`（`~/COS/AGENTS.task.md`・`~/COS/projects/<slug>/AGENTS.task.md` のうちあるもの）を タスクのセッションの決まりとして読む旨
- `cos task update` の使い方（進捗 リードは判断待ちの `--status waiting` `lead` 以外には `--status` を案内せず 困ったら報告と `--note` に書いて止まるよう伝える）
- リード：`brief.md` の内容を「依頼」として入れ 続けて `--prompt-file` の内容
- `lead` 以外：`--prompt-file` の内容を「担当の依頼」として入れ `brief.md` は背景としてパスだけを示す 担当の依頼がないときだけ `brief.md` の内容を入れる（`resume` で新しい会話になるときは 前のセッションの `brief` も「担当の依頼」に入れる）
- `--guide-file` の内容（あれば末尾）

報告の番号 `<n>`

- 同じ役割の報告（`reports/` のファイルと `task.json` の記録）の最大の番号 + 1 再開して別のセッションになっても続きの番号になる
- `cos task start|resume` が `reports/` を用意する 書くのはセッション自身

配置しないもの

- ルールと記憶入口（hook・MCP）は配置しない（作業場所の配置は `cos start` の受け持ち worktree での記憶は `cos hook` の `cwd` 解決で使う）
- 記憶入口の確認：起動するエージェントの通常セッション用の入口（`cos hook status <agent>` の `installed` と同じ判定）が入っていなければ stderr に 1 行と `--print --json` の `warnings[]` に `hook_missing` を出し 起動は続ける（自動で入れない） `antigravity` は `cos hook` の対象外なので警告にしない

終了コード

- エージェントが 0 で終了：0
- エージェントが 0 以外で終了：1（`exit` に元の値を記録）
- 起動に対応しないエージェント：`unsupported_agent`（2）
- エージェント CLI を起動できない（実行ファイルがないなど）：`io`（1） セッションは記録から除き 状態を戻す（`events` に `launch-failed` だけ残す）

`resume`

- `planned`・`active`・`waiting`・`done`・`cleaned` から `active` に戻し `start` と同じ手順で起動する（`lead` はリードのロックを取り 使用中なら `locked`（3）） `abandoned` は `conflict`（4）
- `state: removed` の worktree（片付け後）は 同じ場所 `tasks/<task>/worktrees/<repo>/` に作り直してから起動する（claude は作業フォルダの場所で会話を探すため） ブランチが残っていればそれを 消えていれば `repos/<repo>` の今の `HEAD` から同じ名前で作り `base` を書き換える
- 作り直せない（場所がふさがっている・ブランチが他で checkout 中・Git の失敗）：途中まで作ったもの（Git が失敗して残した worktree とブランチを含む）も戻し 何も変えずに `conflict`（4）か `io`（1） `--print` でも作り直せるかを確かめる
- 作り直したことは最初の指示にも入れる 作り直したあとにエージェント CLI を起動できなければ 状態は `done` に戻す（worktree は残る）
- 同じ役割の直前のセッションに `conversation_id` があり 同じエージェントなら その会話を再開する（claude `--resume <id>`・pi `--session-id <id>`・codex `codex resume <id>`） 新しいセッションの `conversation_id` は同じ値 最初の指示は再開の旨・進捗のメモ・次に書く報告・`--prompt-file`・`--guide-file` の内容（8 章の 1 行を含む）だけ
- 再開の前に その会話がエージェント自身の保存先にあるかを確かめる（claude：`<CLAUDE_CONFIG_DIR または ~/.claude>/projects/*/<id>.jsonl` codex：`<CODEX_HOME または ~/.codex>/sessions`・`archived_sessions` の `rollout-*<id>.jsonl` pi：`<PI_CODING_AGENT_DIR または ~/.pi/agent>/sessions/*/*_<id>.jsonl`） 無ければ（起動直後に閉じて何も保存されなかったなど）新しい会話で起動し `warnings[]` に `{"code": "conversation_missing", "agent", "session", "conversation_id", "hint"}` を出す（stderr にも 1 行） 新しい会話の `conversation_source` は claude・pi では `assigned` codex では終了後の照合による
- 保存先を起動前に確かめられないときは 確かめずにその ID で再開する（pi で `PI_CODING_AGENT_SESSION_DIR` か 利用者・プロジェクトの設定の `sessionDir` があるとき pi は無い ID なら同じ ID で新しいセッションを作る）
- `--new` のときと 会話を再開できないとき（`conversation_id` がない・エージェントが違う・antigravity・会話が見つからない）は新しい会話で起動し 最初の指示に再開であること・前のセッション ID・`progress.note`・前のセッションの報告の内容・最初の依頼（ワーカーは担当の依頼）を入れる
- ルールの除外（8 章）は `resume` にも付ける（Claude Code は付けずに再開すると除いたルールを読み直す）
- `events` の `session` に `resumed`（前のセッション ID）と `conversation`（会話を再開したか）を記録する

`host_env`

- `HC_TERMINAL_ID`・`HERDR_PANE_ID`・`ORCA_AGENT_SESSION_ID` のうち設定されているものを値のまま記録する
- コアはこの値で動作を変えない

`--retry-of`

- `retry_of` に記録するだけ 次のエージェントの選択と連鎖の上限（3 回）は連携層とルールが決める
- `cos task show` は各セッションの `retry_chain`（元をたどった長さ）を返す

### 3.6 `cos task update <task>`

引数

- `--status <状態>`：`active`・`waiting`・`abandoned` のいずれか
- `--note <文>`：`progress.note` を置き換え `events` に記録
- `--progress <n>/<m>`：`0 <= n <= m` の整数
- `--report <file>`：報告の場所を記録（カレントディレクトリからのパス タスクフォルダ内なら相対パス 外なら絶対パス 複写はしない ファイルがなければ `usage`（2））
  - リードのセッションと セッションの外からの実行：タスクの `report`（リードの最新の報告）を書き換える
  - `lead` 以外のセッション（`COS_SESSION` で分かる）：タスクの `report` は変えない
  - どのセッションでも そのセッションの `sessions[].report` と `events`（`report`・`session`・`role`）に残す 過去の報告は `events` を順にたどる
- `--worktree <path>`：外部の worktree を記録だけ足す（Phase 3）

決まり

- どれも指定しない：`usage`（2）
- `--status` で移れるのは `planned`→`active`・`waiting`→`active`・`active`→`waiting` と `abandoned` 以外から `abandoned`（4.3 の図）
- 同じ値の再実行は変化なし（`task.json` を書かない 中断に気づいたときは除く）
- 中断の記録：`start`・`resume`・`update`・`done`・`clean --yes` が `task.json` を書くとき 中断したセッションに `interrupted: true` と `ended_at` を記録し `events` に `session-interrupted` を残す 本当の終了時刻は分からないため `interrupted: true` の `ended_at` は `cos` が気づいた時刻 `exit` は `null` のまま
- 不正な状態遷移・値：`usage`（2）
- `done` は `cos task done` `cleaned` は `cos task clean` だけが書く
- `events` の `kind`：`status`・`note`・`progress`・`report` `by` は `COS_TASK`・`COS_PROJECT` がこのタスクのとき `cos task update (s2)` の形で `COS_SESSION` を添える
- 出力：`cos.task/1`（`lead_running`・`next_report`・`task.json`） `next_report` はセッションの中から実行したとき そのセッションが次に書く報告の絶対パス それ以外は `null`

### 3.7 `cos task done <task>`

- `--report <file>`・`--note <文>`：`update` と同じ
- `active`・`waiting` から `done` へ移す 何も削除しない（`planned`・`abandoned`・`cleaned` は `usage`（2） `planned` は `active` を経る）
- 完了済み：何もせず 0（`--note`・`--report` も書かない）
- リードが稼働中（ロック使用中）：`conflict`（4）
- `--force`：稼働中でも記録だけ `done` にする（`events` の `status` に `forced: true`）
- `--closed-by <語>`：何を閉じて完了になったかを `events` の `status` に `closed_by` として残す（例 `tab` 連携層が使う コアは語を解釈しない 形は役割名と同じ）
- `lead` 以外のセッションの稼働は判定に使わない

### 3.8 `cos task clean <task>`

**削除を伴う唯一のコマンド 既定は計画の表示だけで `--yes` が承認の手段**

引数

- `--yes`：計画を実行する
- `--keep-branch`：ブランチを消さない
- `--force`：未マージのコミットがある worktree も消す（コミットした内容は失わない 未マージのブランチは残し どのブランチにもないコミットは退避する） 未コミットの変更は `--force` でも消さない

消すもの

- `tasks/<task>/worktrees/<repo>/` の worktree（`git worktree remove`）
- `repos/<repo>` の `HEAD` から全コミットに到達できる そのタスクのブランチ（`git branch -d` `cos` が作ったもの `worktrees[].branch_created` だけ）
- 消さないもの：`repos/<repo>`・タスクフォルダ・`task.json`・`brief.md`・`briefs/`・`reports/`・会話ログと知識

計画の判定

- `dirty`：`git status --porcelain` が空でない（追跡外のファイルを含む Git が無視するファイルは含まない ただし記録済みの報告が無視されていれば含む）
- `unmerged_commits`：ブランチと worktree の `HEAD`（別のブランチや detached のとき）のコミットのうち `repos/<repo>` の `HEAD` から到達できない数
- `content_merged`：未マージのコミットがあり その内容がすべて `repos/<repo>` の `HEAD` に入っている（squash・rebase で取り込んだ） ブランチと worktree の `HEAD` のそれぞれについて `HEAD` との分岐点から変えたファイルが すべて `HEAD` で同じ中身なら真（`HEAD` が後から同じファイルを変えていれば偽 共通の履歴がなければ偽 読むだけで何も書かない） 真なら `unmerged` で止めない（ブランチは `git branch -d` の対象外なので残す）
- `running`：リードのロックか いずれかのセッション（ワーカーを含む）のロックが使用中
- `status`：状態が `done` でない
- `--force` で無視するのは `unmerged` だけ `dirty`・`running`・`status` は止める

場所の確認（満たさなければ計画も実行も `conflict`（4））

- `task.json` の `id`・`project` がフォルダと一致する
- `worktrees[].path`・`source` が `tasks/<task>/worktrees/<repo>`・`repos/<repo>` と完全に一致する
- 途中の各段が実ディレクトリで 作業場所の中に収まる
- そこにあるものが `repos/<repo>` の worktree である

動作

- `--yes` なし：計画だけを返して 0（何も消さず ロックも取らない）
- `--yes` で `blocked_by` がある：何も消さず `dirty`（`dirty`・`unmerged` だけのとき）または `conflict`（4） `cos.error/1` に `plan` を含める
- `--yes`：メタデータロックを終わりまで持ち 判定し直してから消す（途中でセッションが始まらない）
- worktree は `git worktree remove` を `--force` なしで消す（計画のあとに変更が入っても Git が断り 何も失わない） 消すごとに `state: removed` を記録する 途中で失敗したら `io`（1） 状態は `done` のままで 再実行すると残りを消す
- worktree の `HEAD` が どのブランチ・タグ・リモート追跡ブランチからも `repos/<repo>` の `HEAD` からも届かないコミットを指すとき（detached のコミット）：消す前にブランチ `<branch>-detached`（使用中なら `-2` から）を作って残す 作れなければ何も消さず `io`（1）
- `--branch` で指定された既存のブランチ・ほかの worktree で checkout 中のブランチと `git branch -d` が断ったブランチは残す（後者は `branches[].error` に理由）
- 消す worktree がなくなったら `cleaned` へ移す（worktree のないタスクと `state: failed` だけのタスクも同じ）
- 片付け済み（`cleaned`）：何もせず 0（`executed: false`）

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
- `lead_running`：`show`・`update`・`done`・`start`・`resume`（終了後）で返す
- `warnings`：`start`・`resume`（終了後）で返す（`cos.launch-plan/1` と同じ形）
- `task.lead`：`show` で返す 表示時に計算し `task.json` には書かない
- `lead_interrupted`・`closed_by`：`show` で返す（3.4）
- `next_report`：`update`・`done` で返す（3.6）
- `task.sessions[].running`・`task.sessions[].interrupted`・`task.sessions[].retry_chain`：`show` のときだけ計算して足す（3.4）

```json
{"schema": "cos.task/1", "ok": true, "lead_running": true,
 "task": {"…": "task.json",
   "lead": {"running": true, "pid": 5151, "agent": "claude", "started_at": "…"},
   "sessions": [{"id": "s1", "role": "lead", "running": true, "interrupted": false, "retry_chain": 0, "…": "…"},
                {"id": "s2", "role": "impl", "parent": "s1", "running": false, "interrupted": true, "ended_at": null, "retry_chain": 0, "…": "…"}]}}
```

`cos.task-list/1`

```json
{"schema": "cos.task-list/1", "ok": true,
 "tasks": [{"id": "…", "scope": "project", "project": "…", "title": "…", "status": "active",
   "progress": {"done": 2, "total": 5, "note": "…"}, "updated_at": "…", "lead_running": true, "lead_interrupted": false, "closed_by": null,
   "lead": {"running": true, "pid": 5151, "agent": "claude", "started_at": "…"}, "legacy": false},
   {"id": "old-task", "project": "chief-of-staff", "path": "tasks/old-task", "legacy": true}]}
```

`cos.launch-plan/1`（`cos task start|resume --print --json`）

```json
{"schema": "cos.launch-plan/1", "ok": true,
 "argv": ["claude", "--session-id", "6f1c…", "--settings", "{\"claudeMdExcludes\": [\"/Users/u/COS/AGENTS.md\", \"/Users/u/COS/projects/p/AGENTS.md\"]}", "最初の指示"],
 "cwd": "/Users/u/COS/projects/p/tasks/t/worktrees/p",
 "env": {"COS_TASK": "t", "COS_PROJECT": "p", "COS_SESSION": "s2", "COS_ROLE": "lead"},
 "prompt": "最初の指示",
 "lock": "task-p--t.lock", "lock_state": {"held": true, "pid": 5151, "agent": "claude", "started_at": "…"},
 "session_lock": "task-p--t.s2.lock",
 "record": {"id": "s2", "role": "lead", "parent": null, "agent": "claude", "model": null, "…": "4.3 の sessions[] と同じ形"},
 "task": "t", "project": "p",
 "rules": {"excluded": ["/Users/u/COS/AGENTS.md", "/Users/u/COS/projects/p/AGENTS.md"],
           "method": "claudeMdExcludes", "task_rules": ["/Users/u/COS/AGENTS.task.md"]},
 "resume": null,
 "warnings": [{"code": "hook_missing", "agent": "claude", "hint": "cos hook install claude"}],
 "supported_agents": ["codex", "claude", "pi", "antigravity"]}
```

- `env`：起動時に足す分だけ（3.5） `COS_SESSION` と `record.id` は表示時点の次の ID（起動時にほかのセッションが先に記録されると変わる）
- `lock`：リードのロック `lead` 以外の役割では `null`
- `lock_state`：`--print` はロックを取らないので `ok: true`・終了コード 0 のまま 表示時点のリードのロックを `{"held": true, "pid", "agent", "started_at"}` か `{"held": false}` で示す `lead` 以外は `null` 連携層は `held: true` なら起動せず既存のタブを選ぶ
- `session_lock`：起動したときに持つセッションのロックの名前
- `rules.excluded`：読ませない指示ファイルの絶対パス（8 章）
- `rules.method`：`claudeMdExcludes`（claude）・`pi-extension`（pi）・`not_needed`（codex・antigravity 元から読まない）・`none`（除くファイルがない）
- `rules.task_rules`：最初の指示で読ませる `AGENTS.task.md`（あるものだけ）
- `resume`：`resume` のとき `{"from": "<前のセッション ID か null>", "conversation": <会話を再開するか>, "status": "<いまの状態>", "worktrees": [{"repo", "path", "branch", "from": "branch|HEAD", "base"}]}`（`worktrees` は作り直すもの） `start` では `null`
- `warnings`：`hook_missing`・`conversation_missing`（3.5） ないときは `[]` `start`・`resume` を実行したときの `cos.task/1` にも同じ `warnings` を入れる
- `supported_agents`：起動に対応するエージェント ID の一覧（連携層が非対応を問い合わせずに判定できる）

`cos.launch-plan/1`（`cos start --print --json`）

- `lock` は `global.lock` または `project-<slug>.lock` `record` は `~/.cos/state/launches/` に書く予定の内容 `env` は `{}`
- `cos start --prompt-file <file>`（複数可）：最初の指示の末尾に足す内容 `prompt` に入る 読めなければ `usage`（2） `--attach`・`--release` とは併用できない
- `lock_state`：オーケストレーターのロックについて上と同じ形（`{"held": false}` か `{"held": true, "pid", "agent", "started_at"}`）
- `supported_agents`：上と同じ
- `record.conversation_id`・`record.conversation_source`：起動する会話（8.2 取り方はタスクのセッションと同じ）
- `resume`：`--resume` のとき `{"from": "<直前の起動の started_at か null>", "conversation": <会話を続けるか>}` 付けなければ `null`
- `warnings`：`--resume` で続ける会話がないとき `[{"code": "conversation_missing", "agent", "conversation_id", "hint"}]`（ID の記録がなければ `conversation_id` は `null`） ほかは `[]`
- `rules`・`session_lock` は持たない（オーケストレーターは作業場所のルールを読むのが正しいため）

`cos.clean-plan/1`

```json
{"schema": "cos.clean-plan/1", "ok": true, "executed": false,
 "task": "t", "project": "p", "status": "done",
 "worktrees": [{"repo": "chief-of-staff", "path": "tasks/t/worktrees/chief-of-staff", "branch": "task/t",
   "dirty": false, "unmerged_commits": 0, "content_merged": false, "action": "remove"}],
 "branches": [{"repo": "chief-of-staff", "branch": "task/t", "action": "delete"}],
 "blocked_by": []}
```

- `status`：いまの状態 実行したあとは `cleaned`
- `action`：同じ引数に `--yes` を付けたときに起きること（実行したあとは起きたこと） `blocked_by` があればすべて `keep`
- `action`（worktree）：`remove`・`keep`・`already_removed`
- `action`（ブランチ）：`delete`・`keep`・`create`（コミットを退避するブランチを作る `commit` にそのコミット） 既にないブランチは載せない `git branch -d` が断ったときは `error` に理由
- `blocked_by`：`{"kind": "dirty|unmerged", "repo": "…"}`・`{"kind": "running", "repo": null, "session": "s2", "role": "impl"}`・`{"kind": "status", "repo": null, "status": "active"}` の配列（`--force` で無視した `unmerged` と 内容が取り込み済みの `unmerged` は入れない）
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
    {"repo": "chief-of-staff", "source": "repos/chief-of-staff", "path": "tasks/herdr-commands-20261209/worktrees/chief-of-staff",
     "branch": "task/herdr-commands-20261209", "branch_created": true, "base": "959fdae", "state": "present", "error": null}
  ],
  "sessions": [
    {"id": "s1", "role": "lead", "parent": null, "agent": "claude", "model": null,
     "cwd": "tasks/herdr-commands-20261209/worktrees/chief-of-staff",
     "started_at": "…", "ended_at": null, "exit": null, "retry_of": null,
     "conversation_id": "6f1c…", "conversation_source": "assigned",
     "report": "reports/s1-lead-1.md", "brief": null, "host_env": {"HC_TERMINAL_ID": "t7"}}
  ],
  "report": "reports/s1-lead-1.md",
  "events": [{"at": "…", "kind": "status", "from": "planned", "to": "active", "by": "cos task start"}]
}
```

フィールド

- `scope`：`project`・`global`（`global` のとき `project` は `null` `worktrees` は空）
- `progress`：`total` が未設定なら `done`・`total` は `null`
- `worktrees[].state`：`present`・`failed`（未作成または作成に失敗 再実行で作る）・`removed`（`cos task clean` 後）
- `worktrees[].error`：`failed` の理由（作成前は `"未作成"`） それ以外は `null`
- `worktrees[].base`：解決したコミット
- `worktrees[].branch_created`：ブランチを `cos` が作ったか（`false` は既存のブランチを使った `clean` は消さない）
- `sessions[].id`：`s1` からの連番
- `sessions[].parent`：起動元のセッション ID（分かるときだけ）
- `sessions[].exit`：エージェントの終了コード 終了前と不明は `null`
- `sessions[].retry_of`：再試行の元のセッション ID（`--retry-of`）
- `sessions[].conversation_id`：取得できた場合だけ（8.2 の取り方 取れなければ `null`）
- `sessions[].conversation_source`：`assigned`（起動前にコアが決めて渡した claude・pi）・`matched`（終了後にセッションログから照合した codex）・`null`（取れていない） 再開したセッションは元の値を引き継ぐ
- `sessions[].report`：そのセッションの最新の報告 未設定は `null`
- `sessions[].brief`：そのセッションへの依頼の控え（`briefs/<session>-<role>.md`） `--prompt-file` がなければ `null`
- `sessions[].interrupted`：中断と記録したときだけ `true`（`ended_at` は気づいた時刻 3.6）
- `events[].kind`：`created`・`worktree`・`branch`・`status`・`session`・`session-end`・`session-interrupted`・`launch-failed`・`note`・`progress`・`report`
- `report`：リードの最新の報告 未設定は `null`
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
  done --> active: resume
  cleaned --> active: resume（worktree を作り直す）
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
| `task-<slug>--<task>.s<N>.lock` | `cos task start`・`cos task resume`（役割を問わず各セッション） | セッションの記録から エージェントの終了と記録の確定まで | 何も記録せず `locked`（3）（ID は毎回新しいので通常は起きない） |
| `task-<slug>--<task>.meta.lock` | `task.json` を書くすべてのコマンド | 読み直し → 書き込みの間だけ（worktree の作成・作り直し・削除を含む） | 最大 2 秒待って `locked`（3） |
| `memory-toml.lock` | `cos project new --memory` | 読み直し → 書き込みの間だけ | 最大 2 秒待って `locked`（3） |

- すべて `<データディレクトリ>/state/locks/`（`COS_MEMORY_HOME` 無ければ `COS_HOME` 既定 `~/.cos`）の `flock` で 異常終了では OS が解放する
- ロックの fd は子プロセスへ継承させない（`O_CLOEXEC`）
- `--print` と読み取りのコマンドはロックを取らず 稼働の判定はロックを待たずに試す
- ワーカー（`lead` 以外）はリードのロックを取らず セッションのロックだけを持つ（稼働の判定用 同時起動は止めない）
- ロックを放す直前に中身を `{"mode": …, "pid": null, "released_at": "…", "last_pid": …}` に書き換える ファイルは消さない（消すと `flock` と競合する） 中身は参考で 稼働の判定は `flock` だけで行う
- 書き込みはすべて同じフォルダの一時ファイルからの `rename`
- `task.json` の権限は `0600`
- 書き込む前に 作業場所 → `projects/<slug>` → `tasks` → `<task>` → `worktrees` の各段が実ディレクトリ（シンボリックリンクでない）で作業場所の中に収まることを確かめる 満たさなければ何も書かない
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

- `tasks/<task>/worktrees/<repo>/` は作業場所の配下なので 作業場所が `[[projects]]` の `paths` にあれば追加の登録なしで同じ project scope に入る（path 最長一致）
- `git common-dir` による一致も `repos/<repo>` を指すため同じ project に解決する
- `cos task new` は `memory.toml` を書き換えない
- worktree の削除後も会話ログと知識は残る

## 8. タスクのセッションのルールと会話 ID

### 8.1 作業場所のルールを読ませない

**タスクのセッションには 作業場所（`COS_WORKSPACE`）の中で作業フォルダより上にある指示ファイルを読ませない**

- 作業場所のルール（`~/COS/AGENTS.md`・`~/COS/projects/<slug>/AGENTS.md` など）はオーケストレーター用 タスクの worktree は作業場所の配下に入るため 上位フォルダを探すエージェントでは混ざる
- 範囲：作業フォルダ（worktree の先頭 worktree がないときはタスクフォルダ）の親から `COS_WORKSPACE` まで 範囲の各フォルダの `AGENTS.md`・`AGENTS.MD`・`AGENTS.override.md`・`CLAUDE.md`・`CLAUDE.MD`・`CLAUDE.local.md`・`.claude/AGENTS.md`・`.claude/CLAUDE.md` のうち実在するもの（`cos` が置いたものに限らない）
- 外さないもの：作業フォルダとその下（リポジトリ自身のルール）・エージェントの利用者全体の設定（`~/.claude/CLAUDE.md`・`~/.codex/AGENTS.md`・`~/.pi/agent/AGENTS.md`・`~/.gemini/`）
- `cos start`（オーケストレーター）は対象外

| エージェント | 方法 | `rules.method` |
| --- | --- | --- |
| claude | `--settings '{"claudeMdExcludes": [<絶対パス>…]}'`（利用者の設定の配列と合算される 作業場所がシンボリックリンク経由のときは実パスも並べる） | `claudeMdExcludes` |
| pi | 同梱の拡張 `cos_command/cos-task-rules.ts` を `-e` で渡し 除くパスを `COS_RULES_EXCLUDE`（JSON 配列）で渡す 拡張は毎回の実行前に pi 自身が見つけた `contextFiles` から除く（残るファイルの順番と見出しは pi のまま `cos hook install pi` の拡張に頼らない） | `pi-extension` |
| codex | なし（Git ルートから下だけを読む） | `not_needed` |
| antigravity | なし（リポジトリのルートで止まる） | `not_needed` |

- 除くファイルがなければ何も足さない（`none`）
- `resume` にも同じ引数を付ける
- 保険として最初の指示に「上位フォルダの作業場所ルール（例 …）はオーケストレーター用で このセッションには当てはまらない 読み込まれていても従わない」の 1 行を入れる
- タスクのセッションにも当てたい決まり（安全境界など）は 利用者が作業場所に `AGENTS.task.md` を置き 最初の指示から読ませる（どのエージェントも自動では読まない名前 中身は利用者が決める）
- `cos` が起動しないセッション（Orca のワーカーなど）には効かない（個別ルール側の書き方で補う）

### 8.2 会話 ID

| エージェント | 取り方 | `conversation_source` | 再開 |
| --- | --- | --- | --- |
| claude | 起動前にコアが UUID を作り `--session-id <uuid>` で渡す | `assigned` | `claude --resume <uuid>`（`--session-id` の使い回しはエラーになるため） |
| pi | 起動前にコアが UUID を作り `--session-id <id>` で渡す | `assigned` | `pi --session-id <id>`（同じ作業フォルダ） |
| codex | 終了後に `$CODEX_HOME/sessions/`（既定 `~/.codex/sessions/`）の `rollout-*.jsonl` の先頭行（`session_meta`）から 作業フォルダが一致し 開始時刻が起動から終了の間の最初のものを照合する | `matched` | `codex resume <id>` |
| antigravity | 未対応（`null` のまま） | — | 新しく起動する |

- codex の照合は 同じタスクで同じ作業フォルダのセッションが起動時か終了時に稼働していたら行わない（取り違えを避ける） ほかのセッションに記録済みの ID は使わない
- オーケストレーター（`cos start`）も同じ取り方で 起動記録 `~/.cos/state/launches/*.json` の `conversation_id`・`conversation_source` に残す
- `cos start --resume`：同じ範囲（全体・プロジェクト）の直前の起動記録（エージェント CLI を起動できなかった `failed` は除く）の会話を続ける エージェントは直前と同じで `--agent` で変えたら新しい会話 会話 ID がない・保存先に見つからないときは新しい会話で起動して `conversation_missing` を出す（stderr にも 1 行）
- 続けるときの最初の指示は 再開の旨と `--prompt-file` の内容だけ 範囲のロックと配置は `--resume` なしと同じ
- 記録の取り込み（COS Memory）には影響しない

## 9. 段階計画と完了条件

Phase 1：プロジェクト作成とタスク作成

- コア：`cos project new|list|show`・`cos task new|list|show`（`--no-worktree` を含む）・最小の `cos task start --role lead`（作業フォルダへの移動・最初の指示・リードのロック・セッションの記録）・`cos start --print --json`
- 連携層：`herdr-cos project new|open`・`herdr-cos task new|open`（リードは `tab.new` で起動）・Mod のパレットに 4 操作

Phase 1 の完了条件

1. `./check.sh` が通る（新規の単体テストを含む）
2. 一時ディレクトリの `COS_HOME`・`COS_WORKSPACE` と一時 Git リポジトリで次を自動テストで確認する
   - `cos project new` の 2 回目の実行で何も変わらない
   - 既存の `project.md` を上書きしない
   - `cos task new` が `tasks/<task>/worktrees/<repo>` に worktree と `task/<task>` ブランチを作る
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

- `cos task start` の役割つき起動と `cos task resume|update|done`（実装済み）
- セッションのロックと `sessions[].running`・ルールの除外（8.1）・会話 ID（8.2）・`lock_state`・`warnings`（実装済み）
- `cos status --json`
- 連携層：`herdr-cos worker start`・`herdr-cos status`・`herdr-cos task done|resume`・`routing.toml`（cos-herdr-app で実装済み。`--focus`・止まったタブの入れ直しは後回し）
- 会話 ID の取得方法の検証
- 完了条件：リードとワーカー 2 つが 1 つのタブで動き `herdr-cos status` に状態が出る 同じタスクのリードの二重起動が終了コード 3 で止まる

Phase 3：片付けと切り替え

- `cos task clean`・中断の記録・`done`・`cleaned` からの `resume`・セッションごとの報告と担当の依頼（実装済み）
- 連携層：`herdr-cos task clean`・`task wait`・`task done --close`・`worker close`・手で閉じたタブの記録・役割ごとの手順（cos-herdr-app で実装済み）
- `--retry-of` の記録と `retry_chain`（実装済み）
- `cos task update --worktree`（Orca 併用 `--no-worktree` は Phase 1 で提供済み）
- 完了条件：未コミット変更・未マージのコミット・稼働中セッションがあると何も消さずに止まる 削除はオーナー承認後のみ

## 10. 未検証事項

- 同梱の pi 拡張（`cos-task-rules.ts`）を `cos task start` から渡したときに 作業場所の `AGENTS.md` が system prompt から消えること（段 0 では同じ処理の試験用拡張で確認済み）
- codex の会話 ID の照合が実際のセッションログで一致すること
- pi で `--session-id` を渡して再開したとき モデルが前の会話を覚えていること
- 実エージェントでの hook・MCP の動作（既存の未検証事項のまま）

確認済み（Phase 2 段 0 2026-12-09）：Pi は上位フォルダの `AGENTS.md` を読む・claude の `claudeMdExcludes` は `--settings` の JSON で効き 再開時も付ける必要がある・codex と antigravity は作業場所の `AGENTS.md` を読まない・claude と pi は渡した ID で会話を保存する・`cos task start` で包んでも Herdr App がエージェントと状態を認識する
