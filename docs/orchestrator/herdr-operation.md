# Herdr App での COS 利用

> **位置づけ**：Herdr App（`herdr-app`・`hc`）で `cos` を使うときの構成と手順（2026-12-09 オーナー承認の設計に基づく）
> 確認の範囲：`herdr-app` 0.1.20・herdr-core（`hc`）0.1.23 のヘルプ・同梱の手引き・型定義と読み取り専用コマンドだけ スペース・タブ・端末・worktree を作る実機確認は未実施
> 実装の状態：コアは Phase 1 分（`cos project new|list|show`・`cos task new|list|show`・`cos task start --role lead`）を実装済み 連携層 `herdr-cos`（herdr-plugins）は Phase 1 分（`project new|open`・`task new|open`・コマンドパレット 1 項目とダイアログ）を実装済み コアと連携層の Phase 2・3 分（`herdr-cos` の `worker start`・`status` など）は段階的に実装する

**Herdr App の画面操作は herdr-plugins の連携層 `herdr-cos` が行い プロジェクト・タスク・起動・記録は `cos` のコアが行う**

- 連携層はコアの `cos ... --json` と終了コードだけを使い コアの内部を import しない
- コアは Herdr App を知らず 問い合わせない
- 生きているセッションの状態（working・blocked など）は Herdr App が持ち タスクの状態と起動記録はコアの `task.json` が持つ
- コマンドの動作と JSON 契約の正本：[`cos project`・`cos task` 基本設計](cos-project-task-design.md)

## 用語

| 用語 | 意味 |
| --- | --- |
| Herdr App | デスクトップアプリ `herdr-app` と端末を保持する `hc`（herdr-core）の組み合わせ 旧 TUI の `herdr`（0.9.5）とは別物 |
| スペース | Herdr App の作業単位 |
| hc 端末 | `hc` が保持する端末 `t7` のような ID・親子関係・ラベルを持つ |
| リード | タスクのタブで最初に動くエージェント |
| ワーカー | リードがタスクのタブ内に起動するエージェント |
| 連携層 | herdr-plugins の `herdr-cos`（CLI）と Mod `herdr-app-cos` |

## 画面との対応

| COS | Herdr App | 作り方 | 中で動くもの |
| --- | --- | --- | --- |
| プロジェクト | スペース（`folder` = `~/COS/projects/<slug>`） | `herdr-app do space.new` | — |
| オーケストレーター | スペースの先頭タブ | `space.new` の `tab`・`argv` | `cos start --project <slug>` |
| タスク | スペース内のタブ | `herdr-app do tab.new {space, name, folder, argv}` | `cos task start <task> --role lead` |
| ワーカー | タスクのタブ内の分割ペイン | `hc run --bg --parent <リード> --label herdr.space=… --label herdr.tab=…`（代替は `herdr-app do pane.split`） | `cos task start <task> --role <役割>` |

- タブとペインの `argv` は常に `cos` コマンドにする（ロック・作業フォルダ・記録をコアが担う）
- ペインの作業フォルダはコアが決める（`pane.split` に `folder` 引数がないため `cos task start` が移る）
- リードの起動は Phase 1 では `tab.new`（親子関係なし 待ち合わせは `report.md` と `herdr-cos status`） Phase 2 で `hc run` の親子（`hc wait --children`・`hc send` が使える）を検証して使えれば切り替える
- ワーカーはリードの子として起動し `--outlive-parent` は付けない（リードが終われば一緒に終わる）
- 孫ワーカーの起動はタスクの依頼に書かれたときだけ行う

### 命名

| 対象 | 名前 | 例 |
| --- | --- | --- |
| スペース | プロジェクトの slug | `chief-of-staff` |
| オーケストレーターのタブ | `orchestrator` | `orchestrator` |
| タスクのタブ | タスク ID | `herdr-commands-20261209` |
| ペイン | `<役割>:<エージェント>` | `lead:claude`・`impl:codex` |
| hc 端末の名前 | 付けない（32 文字の上限と全端末での一意性のため） | — |
| hc 端末のラベル | `cos.project=<slug>`・`cos.task=<task>`・`cos.role=<役割>`・`cos.session=<s番号>` | `cos.role=impl` |

名前が重なったとき

- スペース：同じ名前で `folder` も同じなら既存を選ぶ `folder` が違えば `<slug>-2` から空いている番号を付けて作る
- タスク ID：`tasks/<task>/` が既にあればコアが終了コード 4 を返し 連携層は自動で番号を付けない
- タスクのタブ：同じスペースに同名タブがあれば既存を選ぶ
- ペイン：同じタブで同じ `<役割>:<エージェント>` が稼働中なら `<役割>-2:<エージェント>` の形で番号を付ける 終了済みのペインは残す
- 判定は ID とラベルで行い 名前は表示用に限る
- 利用者が付け直した名前は上書きしない（作成時に 1 回だけ付ける）

## 連携層のコマンド

各コマンドは「コアを呼ぶ → Herdr App を操作する → 結果を JSON で返す」の順で動く

| コマンド | 呼ぶコア | Herdr App での操作 |
| --- | --- | --- |
| `herdr-cos project new <slug>` | `cos project new --json` | `project open` と同じ |
| `herdr-cos project open <slug>` | `cos project show --json` | スペースを `folder` で探し なければ作る 稼働中のオーケストレーターがいなければタブで `cos start --project <slug>` |
| `herdr-cos task new <task>` | `cos task new --json` | `task open` と同じ |
| `herdr-cos task open <task>` | `cos task show --json` | プロジェクトのスペースにタブを作りリードを起動 同名タブ・稼働中のリードがあれば選ぶだけ |
| `herdr-cos worker start` | `cos task start --print --json` | 呼び出し元のタブにペインを作り `cos task start --role <役割>` を起動 |
| `herdr-cos task resume <task>` | `cos task show --json` | タブで `cos task resume` |
| `herdr-cos task done <task>` | `cos task done --json` | タブを閉じるかをオーナーに確認（自動で閉じない） |
| `herdr-cos task clean <task>` | `cos task clean --json` → 承認後 `--yes` | 確認ダイアログを出す |
| `herdr-cos status` | `cos task list --json` | `hc ls --json`・`herdr-app ls` を読み 記録とライブ状態を突き合わせる |

- コアが失敗したら連携層は何も開かない
- 連携層はコアの判断（ロック・競合・削除可否）を上書きしない
- Mod `herdr-app-cos` はコマンドパレットに操作を並べ 中では `herdr-cos` を呼ぶ
- オーケストレーターとリードも同じ `herdr-cos` を端末から呼ぶ（Herdr App の外では使えない）

## 一日の流れ

1. プロジェクトを開く：パレットまたは `herdr-cos project open <slug>` でスペースとタブ `orchestrator` が開く
2. タスクを作る：オーケストレーターが `herdr-cos task new <task> --brief brief.md` を実行し タブ `<task>` でリードが worktree で起動する
3. ワーカーが動く：リードが `herdr-cos worker start --role impl` などを実行し タブ内のペインでワーカーが動く 結果ファイルのパスを `hc send` で返し リードが `cos task update --progress` で記録する
4. 結果を確かめる：オーケストレーターが `herdr-cos status --json` と `report.md` を照合して報告し `cos task done` を記録する
5. 片付ける：`herdr-cos task clean <task>` の確認ダイアログでオーナーが承認すると `cos task clean --yes` が走る タブはオーナーが閉じる

- 依頼と返却の正本はファイル（`brief.md`・`report.md`）で `task.json` から参照する
- 連絡は hc の `hc send`・`hc wait --children` を使い コアは連絡を中継しない
- 会話の記憶は `cos schedule` の定期実行と hook で取り込まれ worktree は作業場所の配下なので同じ project scope に入る

## 状態の分担

| 情報 | 持ち主 | 読み方 |
| --- | --- | --- |
| タスクの状態・進捗 | コア `task.json` | `cos task list\|show --json` |
| セッションの起動・終了・終了コード | コア `task.json` の `sessions[]` | 同上 |
| 稼働中か | コアのロックとホスト | `cos project show`・`cos task show` |
| working・idle・blocked・done・error | Herdr App（hc の状態） | `herdr-cos status` |
| どのタブ・ペインか | Herdr App | `herdr-cos status` が `cos.*` ラベルと `host_env` で突き合わせる |

二重起動の防止

- オーケストレーター：コアの `project-<slug>.lock`（終了コード 3）
- タスクのリード：コアの `task-<slug>--<task>.lock`（終了コード 3）
- ワーカー：コアのロックなし 同じ役割の稼働中ワーカーは連携層が重ねて作らない
- スペース・タブ：連携層が `folder`・タブ名・ラベルで既存を探してから作る

Herdr App の外（Orca や素の端末）では `cos task list --json` だけを読み ライブ状態は `null` になる

## 上限に達したときの切り替え

- 検知：ホストの状態 `blocked`・`error`・hc の親への自動通知・`hc read`
- 判断：オーケストレーターまたはリードが `routing.toml` の候補の順で次のエージェントを選ぶ
- 起動：`herdr-cos worker start --agent <次> --retry-of <s番号>` → コアが `retry_of` を記録する
- 前提：前のセッションが止まったことを `cos task show`（`ended_at`）または `hc get` で確かめる
- 連鎖の上限（3 回）は記録をもとに連携層とルールが判断し コアは `retry_chain` の長さを返すだけ

## ルールとモデル定義の置き場所

**ホストに依存する委任の手順とモデルの選び方は Herdr App 側に ホストに依存しない判断の決まりは個別ルール `AGENTS.md` に COS 自身の処理の設定は `~/.cos/config.toml` に置く**

| 置き場所 | 置くもの |
| --- | --- |
| `${HERDR_APP_HOME:-~/.config/herdr-app}/cos/routing.toml` | モデルの呼称（`[models]`）・役割ごとの候補（`[roles]`）・切り替えの上限（`[fallback]`） 利用者が直接編集 |
| `${HERDR_APP_HOME:-~/.config/herdr-app}/cos/delegation.md` | 利用者が足す委任の決まり（任意） |
| herdr-plugins の `herdr-app-cos/config.example/routing.toml`・`skill/SKILL.md` | 原本例と委任の手順（`herdr-cos --skill` で表示） |
| 個別ルール `AGENTS.md` | 確認の粒度・依頼の整理の型・安全境界・範囲・返答の書き方 |
| `~/.cos/config.toml` | 学習・要約の実行役（`[functions.*]`）・ホストなしで起動するときの既定のエージェント（`[default]`・`[projects.<slug>]`・`[agents.<agent>]`） |

- Herdr App では `herdr-cos` が `routing.toml` から選んで `--agent`・`--model` を必ず明示し `config.toml` の既定を上書きする
- hc のテンプレート（`~/.config/herdr-core/templates/`）は役割の定義に使わない（切り替えの順を持てないため）
- `routing.toml` の検査は `herdr-cos config check` 役割ごとの解決結果は `herdr-cos routing --json`

## Orca との違い

| 操作 | Orca | Herdr App | 受け持ち |
| --- | --- | --- | --- |
| ワーカー起動 | `orca orchestration worker-start` | `hc run`・`herdr-app do tab.new` | 起動の中身は `cos task start` 画面は連携層 |
| worktree 作成 | Orca が作る | Herdr App の New worktree（既定 `~/.herdr/worktrees`） | コアの `cos task new` |
| 依頼の受け渡し | `--spec`・`--spec-file` | `hc run` の最初の指示 | `brief.md` を `cos task start` が最初の指示に入れる |
| 返却 | `worker_done` | `hc send <親>` | `report.md` と `cos task update --report` |
| 待ち合わせ | Orca が親を起こす | `hc wait --children any\|all` | ホストの機能をそのまま使う |
| 状態の確認 | `worker-show`・`worker-read` | `hc get`・`hc read`・`hc ls` | `herdr-cos status` |
| 再試行 | `--retry-of` | なし | コアの `retry_of` 記録 |
| 判断待ち | `gate-create` | なし | コアの `status: waiting` |
| 二重起動 | なし | なし（名前の一意性のみ） | コアのロック |

- Orca との併用は続ける Orca 用の連携層は作らず 利用者の補助（`~/COS/local/`）とルールで扱う
- Orca でも `cos task` を `--no-worktree` と記録だけで使える（`--no-worktree` は Phase 1 外部 worktree の記録は Phase 3）
- TUI の `herdr` の連携層は作らない（未対応）

## 未検証事項

Herdr App・hc

- `hc run --label herdr.space=… --label herdr.tab=…` で作った端末のタブ内での配置とタブ名
- `herdr-app do` で作った端末が呼び出し元の hc 端末の子になるか
- `herdr-app do <mod>.<command>` に引数を渡せるか
- `hc ls --json` の各端末にラベルと状態が入るか
- `cos task start` がエージェントを子プロセスとして包んだときに Herdr App がエージェントと状態を認識するか
- `tab.new` の `folder` と `cos` 側の作業フォルダ移動の組み合わせ
- Herdr App を本番と分けて試す方法（`HERDR_APP_HOME`・`HC_SESSION`）
- `${HERDR_APP_HOME}/cos/` に Mod 以外のファイルを置いたときに Herdr App が無視するか

コア・エージェント

- Pi が上位フォルダの `AGENTS.md` を読むか
- タスクのセッションの会話 ID の取得方法
- Herdr App 内で起動したエージェントのログ取込と hook・MCP の動作
