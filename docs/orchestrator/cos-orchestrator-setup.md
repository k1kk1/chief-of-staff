# COS オーケストレーターのセットアップと利用

**導入した `cos` コマンドで設定・プロジェクトの登録・起動・委任・返却確認まで進める**

- 手順のコマンドはすべて導入後の `cos`（実行する場所は各手順に記載 原本リポジトリのルートで実行する必要はない）
- 利用時の共通ルール：`~/.cos/AGENTS.md`（`cos setup` が置く 編集元は原本の `src/cos_orchestrator/home/AGENTS.md` で `.cos/AGENTS.md` はそこへのリンク）
- 対象プロジェクトの開発ルール：そのプロジェクト自身のルール
- COS Memory の Pi Manager：オーケストレーターとは別の役割

## 導入：cos

1. uv がない端末では `brew install uv`
2. `uv tool install <原本リポジトリの絶対パス>` を実行（開発中は `--editable` を付ける。uv がない場合は `pipx install` か `python3 -m pip install --user`）
3. リポジトリの外のフォルダで `cos --help` と `cos status` が動くことを確認（`PYTHONPATH` は不要）
4. 旧 `cos-memory` 実行スクリプトは廃止済みで、実行時互換性はありません。公開コマンドは `cos` です。既存登録済みの Claude Code hook・launchd は自動変更されず、この担当では変更していません。オーナー承認後に指定担当が `cos hook install claude --project-dir <プロジェクト>` / `cos schedule install` で切り替えます。

- 更新：`uv tool install --reinstall <同じパス>`（`--editable` の場合は不要）
- 原本リポジトリでの開発用：`PYTHONPATH=src python3 -m cos_orchestrator ...` も使える（利用の手順には使わない）

## 初回設定：setup と設定ファイル

`cos setup` は起動時の既定（既定のエージェント・機能ごとの LLM・プロジェクト登録）を決める場所 `cos start` はその既定でそのまま起動する（COS-013）

| コマンド | setup が済んでいない | setup が済んでいる |
| --- | --- | --- |
| `cos`（引数なし）・`cos start`・`cos restart` | 端末なら `cos setup`（対話）→ 続けて起動 端末でない・`--print` は案内して終了コード 2（何も書かず 何も起動しない） | 質問せずに起動（未登録のフォルダは自動で登録して開く） |
| `cos setup` | 作成する | 再実行で既定を変更できる（変えた表だけを書く） |

- 「setup が済んでいる」の判定：`cos status` の「足りないもの」のうち `~/.cos/config.toml` とオーケストレーターのエージェント（`[default] agent` か `[functions.orchestrator]`）・共通ルール・COS Memory の設定の4つが無いこと
- 設定ファイルを読めない場合：`cos` も setup を始めず 案内だけを出す（直し方は「ファイルを直す」）
- `cos` と `cos start` は同じ挙動（引数なしの `cos` は `cos start`）  `--project`・`--global`・`--new` などの指定は setup の後の起動にそのまま使う
- 対話の途中で入力が終わった場合（Ctrl-D）：最初の質問より前は何も書かない それ以降は終わった段階を残し 続きは `cos` か `cos setup`

1. 取り込みを許可するプロジェクトのフォルダで `cos`（または `cos start`）を実行（setup の質問に答えると そのまま起動する 未登録のフォルダはこのとき自動で登録）  質問なしで済ませるなら `cos setup --register`（端末から `--register` なしで実行すると対話）
2. `~/.cos/config.toml`（既定のエージェント 対話では `orca agent installed` の一覧から選び Enter で Orca の既定）を作成
3. 共通ルール `~/.cos/AGENTS.md`・`CLAUDE.md`・`.hermes.md`・`config.example.toml`・`skills/cos-setup/SKILL.md` を置く（パッケージに同梱 既存のファイル・リンクは上書きしない）
4. COS Memory の `~/.cos-memory/`（DB・設定・鍵）を作成
5. 今のフォルダを `~/.cos/projects/<slug>.md` と `~/.cos-memory/config.toml` の `[[projects]]` に登録
6. `cos status` の「足りないもの」が「なし」なら完了

- 原本リポジトリを開発する端末：`~/.cos` を原本の `.cos/` へのリンクにしてもよい（`ln -s "$REPO/.cos" "$HOME/.cos"`）  その場合は共通ルールがすでにあるため置かない
- プロジェクトの登録の連動：`cos setup` は `~/.cos/projects/` の登録をすべて COS Memory の `[[projects]]` にも登録する  ルートを含む `[[projects]]` があれば足さない  同じ ID で別のパスがあれば足さずに表示する  既存の記述は変えない
- `cos` の自動登録・`cos start --register` で登録した場合も COS Memory に登録する  `~/.cos-memory/` が無い場合は案内だけを出し 次の `cos setup` で登録する
- 非対話：`cos setup --yes`（Orca の既定のエージェント・モデルは指定なし）  別のエージェント：`cos setup --agent <ID> --model <モデルID> --effort high`
- 既存の設定ファイルは上書きしない  作り直す場合は `~/.cos/config.toml` を消してから `cos setup`
- `cos setup` の対話（端末から実行し `--yes` なしの場合）：`cos status` と同じ順に 機能ごとの LLM（オーケストレーター・委任・学習・会話木の要約 Enter で変更なし）→ プロジェクト登録（今のフォルダが未登録なら slug を入力して登録）
- 既存の設定への機能ごとの変更：`cos setup --<機能>-agent <ID>`（`--orchestrator-`・`--delegate-`・`--learn-`・`--ct-summary-` と `-model`・`-effort`）  その `[functions.<機能>]` だけを書き換え 他の行は残す  agent を変えると旧 agent の model・effort は外れる  不正な値では書き換えない
- Orca の一覧が取れない場合：「確認不能」と表示し `--agent` の指定が必要
- 設定がない・`[default] agent` がない場合：起動・委任は止まり `cos setup` か `--agent` を求める（組み込みの既定のエージェント・モデルはない）
- 設定ファイルは端末ごと  雛形は `~/.cos/config.example.toml`
- 設定の置き場所の変更：環境変数 `COS_HOME`（既定 `~/.cos`）と `COS_MEMORY_HOME`（既定 `~/.cos-memory`）
- 導入した版を更新しても 置いた共通ルールは書き換えない  新しい版にするには `~/.cos/AGENTS.md` を消して `cos setup`

| 設定 | 意味 |
| --- | --- |
| `[default] agent` | 起動・委任の既定のエージェント ID（`orca agent installed` の `id`） |
| `[agents.<ID>] model`・`effort` | そのエージェントの起動時のモデルと effort（effort はモデルの指定が必要） |
| `[projects.<ID>] agent` | Task Workspace の `project_ids` がこの ID のときの委任先 |

- エージェントの決定順：コマンドの `--agent` → `[projects.<ID>]` → `[default]`
- モデル・effort の決定順：コマンドの `--model`・`--effort` → `[agents.<ID>]` → 指定なし（Orca 側の既定）

## 端末ごとの追加ルール：AGENTS.local.md と local/

| 置き場所（追跡外） | 役割 |
| --- | --- |
| `~/.cos/AGENTS.local.md` | 利用者個人の好み（報告の形式など） `~/.cos/AGENTS.md` より先に読まれる |
| `~/.cos/local/styles/<名前>.md` | `delegate --style <名前>` で渡すスタイル 先頭に `---`・`pi_skill: <スキル>`・`---` を置くと作業手順のスキルも渡す |
| `~/.cos/local/skills/<スキル>/SKILL.md` | スタイルが指すスキル |
| `~/.cos/local/skills/task-brief/SKILL.md` | あれば委任のたびに「最初に読む」手順として渡す |

- 無くても cos は動く  共通の動作（4要素と Git 状態の受け渡し）だけになる
- 既存端末に残る過去の配布状態：`~/.cos/local/styles/*.md` と `.pi/skills/{task-brief,pi-*}/` の写し（COS-007）  これらは互換用の既存状態であり 新規セットアップが複製・依存する原本ではない
- 現行の正本：汎用 brief は `~/src/agent-skills/work-brief` COS固有の委任条件・作業スタイルは `config/orchestrator/` 既存の `.pi/skills/` と `pi_skill` frontmatter は互換用の非正本として保持する
- `.hermes/styles/*.md` は参照移行・追跡整理まで残る旧置き場で この移行期間は新旧の重複がある

## 振り分け：cos と cos start

`cos`（引数なし）と `cos start` は実行した場所から開くオーケストレーターを決める（COS-008）  setup が済んでいなければ どちらも振り分けの前に setup から始める（端末でなければ止まる）

| 実行した場所 | 開くもの |
| --- | --- |
| 登録済みプロジェクトのルートの中・そのリポジトリの worktree | そのプロジェクト用（`COS Orchestrator | <slug>`） |
| `~/.cos/projects/<slug>/` | そのプロジェクト用 |
| `~/.cos` の中（それ以外） | 全体用 |
| 未登録のフォルダ | 質問せずに登録して そのプロジェクト用を開く（COS-019） |
| ホームフォルダの直下・一時フォルダ（`/tmp`・`/private/var/folders` など）・`/` | 登録せず全体用 |

- 同じタブ名のセッションが開いている場合：新しく起動せず そのセッション ID を表示
- 自動登録のルート：Git の中ならリポジトリのトップ（worktree なら本体リポジトリ） Git の外なら打ったフォルダ  slug は既定でフォルダ名（使用中なら `-2` などを付ける）  非対話でも登録する
- 目印：ルートに `.cos/project.toml`（slug・登録日）を作る  既存の `.cos/` のファイルには触れない  Git には `.git/info/exclude` に `.cos/`（`.cos/` が追跡下なら `.cos/project.toml`）を足して出さない  利用者の `.gitignore` は変えない
- 登録した結果：`~/.cos/projects/<slug>.md` と COS Memory の `[[projects]]`  登録したら1行で知らせ 取り消し方を併記する  2回目からは登録しない
- 目印の無い既存の登録：そのまま開き 目印を足す  目印と登録の食い違いは `cos status` に「食い違い」として出る
- 間違えて登録した：`cos project list` で確認し `cos project remove <slug>`  目印・登録ファイル・`[[projects]]` の行を消す  学習済みの知識と取り込んだ会話の記録・作業場所 `~/.cos/projects/<slug>/` は残す
- `cos project add`・`merge`・`access` は COS Memory の `[[projects]]` の管理（従来どおり）  `cos project remove <ID>` は登録が無い ID なら `[[projects]]` の行だけを消す
- `--print`：未登録のフォルダでは登録せず終了コード 2
- 除外の場所でも登録する：`cos start --register`（slug を変えるなら `--project <slug>`）  既存の登録は上書きしない
- 全体用：`cos start --global`  `--project <slug>` は従来どおりそのプロジェクト用
- 対象：`cos`・`cos start`・`cos restart`

## 全体像：cos status

`cos status` は設定と状態を1画面に出す  読み取りだけ（設定・DB を書き換えない モデルを呼ばない エージェントを起動しない）

| 区分 | 内容 |
| --- | --- |
| 機能ごとの LLM | オーケストレーター・委任・学習（learn）・会話木の要約の agent・モデル・effort と設定元（`[functions.<機能>]`・`[functions.default]`・`[default] agent`＋`[agents.<ID>]`・COS Memory の互換設定 `[review]`）  未設定は「未設定（既定 ○○）」と直し方の1行 |
| プロジェクトとオーケストレーター | 全体用と登録済みプロジェクトごとのセッションの有無（`orca agent list` 読めなければ「確認不能」）  今のフォルダの印 |
| 毎朝の定期実行（launchd） | `cos schedule status` と同じ行（plist・launchd の登録・前回の learn・前回の自動実行） |
| 足りないもの | 設定ファイルが無い・共通ルール（`~/.cos/AGENTS.md` など）が無い・COS Memory の設定を読めない・COS Memory の `[[projects]]` が無い・登録済みプロジェクトが `[[projects]]` に無い・オーケストレーターと委任の agent が `orca agent installed` に無い・学習と要約のコマンドが PATH に無い・Apple FM の設定で `/usr/bin/fm` が無い・`fm/*` のモデルの設定で `fm serve` が起動していない |

- 任意のもの（`~/.cos/local/` と毎朝の定期実行）は足りないものに数えない  定期実行が未登録なら定期実行の欄に「未登録（任意）」と出す
- 学習と要約の選択：COS Memory の選択（`cos_memory.function_select`）をそのまま表示
- Apple FM：agent `apple-fm` は `fm respond` を直接呼ぶため `fm serve` は不要  Pi 経由の `fm/*` のモデルだけ `fm serve`（`~/.pi/agent/models.json` の `providers.fm.baseUrl` 既定 `127.0.0.1:1976`）が必要
- 従来の取込の状況：`cos status --ingest`（`--project <ID>` などの引数付きも COS Memory の status へ渡る）

## 起動：start と会話木の入口

1. `cos start --global`（または `~/.cos` で `cos`）を実行
2. 設定のエージェントが `~/.cos` を作業場所として全体用で起動し タブ名が `COS Orchestrator | 全体` になる
3. 起動後に Orca で表示名を確認
4. オーケストレーターは `~/.cos/AGENTS.md` と対象プロジェクトの登録を読み 依頼を整理

- 全体用の担当：制限なし（登録・振り分け・全体の状況・直接の作業）
- 全体用の最初の指示：会話木の入口に加え 登録済みプロジェクトごとの状況（プロジェクト用セッションの有無・未照合の委任・Orca の自動実行の最新・台帳 `.aidd/README.md` のキューと次の一手）  取れない項目は「確認不能」
- 同じタブ名のセッションが開いている場合：新しく起動せず そのセッション ID を表示（Orca でそのタブを使う）
- Orca の一覧が取れない場合：起動しない  重複を承知で起動するときだけ `--new`

- 別のエージェントで起動：`start --agent <ID>`（`--model`・`--effort` も指定可）
- 起動せずに渡す内容だけ確認：`start --print`
- 最初の指示に入るもの：会話木の入口 `$COS_MEMORY_HOME/conversation/index.md`（既定 `~/.cos-memory`）の本文・更新時刻・会話木の状態（会話・件数・最新 view・未要約）
- 入口を読めない場合：更新時刻と状態を「確認不能」として起動
- 入口の渡し方：起動コマンドの最初の指示に入れる  エージェントの hook やルールの読込に依存しない
- 更新時刻は `index.md` のもの（`ct sync` が毎朝更新）  最終取込の時刻とは別
- タブ名の変更に失敗した場合：再起動せずエラーを表示  会話木は `COS Orchestrator |` のタブだけを取り込むため 会話の前に手で名前を付ける
- 会話木への記録：現在は Claude Code で起動した場合だけ（下の「関連する置き場所」）  `pi` など他のエージェントで起動した会話は記録されない
- Orca の作業場所：`--worktree` の既定は `path:~/.cos` を展開したパス  Orca に別の名前で登録した場合は `--worktree` で指定

### 開き直したときの古いタブ：[orca] stale_tab

**`--new` で開き直したとき 同じ名前の古いタブを付け替え 今使うタブだけを `COS Orchestrator | <全体 or slug>` にする**

- 設定：`~/.cos/config.toml` に `[orca]` と `stale_tab = "旧 | {title} {until}まで"`（端末ごと 雛形は `~/.cos/config.example.toml`）
- `{title}`：古いタブの元の名前  `{until}`：古いタブを最後に使った時刻（`orca agent list` の `updatedAt` 例 `11/29 09:15` 取れなければ開き直した時刻）  ほかの `{…}` は設定の誤りとして起動を止める
- 付け替える時：新しいタブの起動に成功し 新しいタブに名前を付ける直前  同じ名前のタブが `orca agent list` にあるときだけ（`orca chat rename --session <id>`）
- ふだんの `cos` / `cos start`：今どおり開いているタブへ案内し 付け替えない（Orca で開いているタブは状態が done でも使える）
- 未設定：付け替えない（従来の挙動）  古いタブは設定にかかわらず閉じない
- 付け替えに失敗した場合：警告を表示し 新しいタブには元の名前を付ける（古いタブは手で付け替える）
- 確認：`cos status` の「端末の設定」に `stale_tab` の値（未設定なら「未設定（付け替えなし）」）

## プロジェクト用：start --project

1. `~/.cos/projects/<slug>.md` の登録を確認（`- ルート: <絶対パス>` が必要）
2. 任意の場所で `cos start --project <slug>` を実行（登録済みのルートの中なら `cos` だけでよい）
3. 作業場所 `~/.cos/projects/<slug>/` が作られ タブ名が `COS Orchestrator | <slug>` になる

- 作業場所：対象のルートではなく専用ディレクトリ  対象の開発用ルールとオーケストレーターのルールを混ぜない
- 作業場所のルール：`AGENTS.md` を起動のたびに生成（共通ルール `~/.cos/AGENTS.md` と登録ファイルへのパス・担当範囲）  `CLAUDE.md` は `@AGENTS.md`  `.hermes.md` は `AGENTS.md` へのリンク  編集は共通ルールと登録ファイルで行う
- Orca への登録：作業場所が Orca の作業場所に無ければ `orca repo add --kind folder` で一度だけ登録  `--worktree` を指定した場合は登録しない
- 最初の指示：担当範囲（ルート・`git worktree list` の worktree・そのプロジェクトの Task Workspace）・範囲外の確認ルール・そのプロジェクトの会話木の入口
- 会話木の入口：既定 `$COS_MEMORY_HOME/conversation/projects/<slug>/index.md`  登録ファイルの `- 会話木: <パス>` で上書き  無ければ「確認不能」
- エージェントの決定順：`--agent` → `[projects.<slug>]` → 設定の既定
- 範囲外の確認：範囲外への書き込み・委任・コマンド実行の前に確認のメッセージを出す  読むだけは確認しない  オーナーが「進めて」と返したら実行し 範囲外で作業したことを報告に1行残す
- 同じタブ名のセッションが開いている場合：全体用と同じく新しく起動しない

**確認のメッセージの例**

```
⚠ 担当範囲の外の作業です
- このセッション：chief-of-staff（~/src/chief-of-staff）
- 依頼の対象：~/src/f1-metrics
このまま進めますか？ 全体用か f1-metrics 用のセッションに任せることもできます
```

**読込の入口（ルール）**

- Claude Code：`~/.cos/CLAUDE.md` の `@AGENTS.md`
- Hermes：`~/.cos/.hermes.md` から `AGENTS.md` への相対リンク
- Pi・Codex：利用時の共通ルールを直接参照
- 読込境界：実パスの親にある開発用ルールも読み得るため 各エージェントに投入される全プロンプトが同一とは限らない
- 確認済み（2026-11-28）：`~/.cos` で起動した Claude Code の新規セッションに `.cos/AGENTS.md` が入り、ルートの `AGENTS.md` の本文は入らない
- 未確認：Pi・Codex の新規セッションでの実際のルール読込

## 登録：cos-setup とプロジェクト情報

1. オーケストレーターに `cos-setup` スキルを使うよう依頼
2. `~/.cos/projects/` の既存登録を確認
3. 対象ルートと対象のルールを確認
4. プロジェクト名・絶対パス・委任先・作業ディレクトリ・起動方法・返却方法・変更範囲・承認事項をオーナーと確認
5. 合意内容を `~/.cos/projects/` にプロジェクトごとのファイルとして記録し 読み返す
6. 実作業はオーナーの依頼を受けてから開始

- Chief of Staff の登録：`~/.cos/projects/chief-of-staff.md`（2026-11-28 登録）
- 登録手順の正本：`~/.cos/skills/cos-setup/SKILL.md`（編集元は原本の `src/cos_orchestrator/home/skills/cos-setup/SKILL.md`）
- 対象プロジェクトのルールを共通ルールへコピーしない

## 委任：Pi Manager と delegate

1. 登録内容と対象の Git 差分を確認し 他の作業との担当重複を避ける
2. Goal・Context・Constraints・Done when を整理
3. 作業に応じた入口を選択し 4要素と変更可能な範囲を渡す
4. 起動後のセッションと役割を確認

**COS Memory の AIDD 開発：Pi Manager**

- 対象リポジトリのルートで `.aidd/scripts/pi-manager.sh` を実行
- 既定の指示は「再開」  引数で別の指示を渡せる
- Manager は `.aidd/README.md` の台帳と対象チケットを使って進行
- この入口を COS オーケストレーターの開発担当と同一視しない

**オーケストレーター開発・単発作業：delegate**

- このリポジトリ固有の委任・返却条件：`config/orchestrator/delegation.md`（AIDD Managerとの適用範囲の区別を含む）
- `cos delegate --help` で必須引数を確認
- `--workspace` なしの委任先：`cos delegate` を実行したフォルダの Git リポジトリ（worktree ならその worktree）  起動場所と着手時の Git 状態はそのリポジトリのもの  対象のフォルダで実行する
- `--style <名前>`（省略可）：`~/.cos/local/styles/<名前>.md` を使う  無い名前は起動しない  リポジトリの原本は `config/orchestrator/styles/<名前>.md`  原本は受け手への指示を含む汎用文書で 配布時に既存形式の frontmatter を付ける場合も製品の互換性は維持する
- `--goal`・`--context`・`--constraints`・`--done-when` に各要素を指定
- 委任先：設定の決定順で選ぶ  `--agent <ID>`（`orca agent installed` の `id`）で上書き
- 既存の Task Workspace を使う場合：`--workspace` に既存タスクの絶対パス `--repo-alias` に登録済みリポジトリの別名を指定  起動したエージェント ID は `task/launches/<セッションID>.json` の `agent` に記録
- Task Workspace がない場合：`--project <ID>` で設定の `[projects.<ID>]` を適用
- プロンプトの中身：既定は4要素と着手時の Git 状態だけ  `~/.cos/local/` にスタイル・task-brief があればそのパスも入る
- 作業手順の渡し方：利用者端末のスタイルに既存の `pi_skill` があれば対応するスキルを `~/.cos/local/skills/<スキル>/SKILL.md`・対象の `.pi/skills/<スキル>/SKILL.md` の順に探す  対象に `.pi/skills` があり Pi で起動する場合だけ先頭に `/skill:<スキル>` を付ける  スタイル原本は `config/orchestrator/styles/` で このプロジェクト固有の委任条件は `config/orchestrator/delegation.md` に記録
- 互換の入口（開発用）：`python3 -m cos_orchestrator.pi_delegate`（既定のエージェントは `pi`  `--agent` で変更可）
- 登録元に未コミットの変更がある場合：委任は止まらない  worktree は登録元の最後のコミットから作られ 未コミットの変更は含まれない  変更の一覧は Task Workspace の `task/source-changes/<別名>.json` とプロンプトに入る  必要な変更は委任前にコミット
- Workspace の作成と起動時の条件：`docs/orchestrator/workspace-context-contract.md` を参照
- 起動結果が不明な場合：重複起動せず Orca で既存セッションと予約を確認

## 返却確認：通知・収集・照合

1. 作業担当から `orca orchestration send` でオーケストレーター宛てに結果を通知してもらう  宛先や通知形式は `orca orchestration send --help` で確認
2. 作業セッションの終了と対象セッションを確認
3. `cos collect --workspace <タスクの絶対パス> --session <セッションID>` を実行
4. 返却・変更・検証結果を各 Done when と照合し 未確認を区別
5. `cos verify --workspace <タスクの絶対パス> --session <セッションID> --done-when-met <yesまたはno> --evidence <照合根拠>` で照合結果を記録

- `--evidence` は複数回指定可能
- 旧来の `python3 -m cos_orchestrator.pi_task_return collect|verify`（開発用）も同じ動作  どのエージェントの返却も同じ手順
- 通知や収集だけでは完了扱いにしない
- 確認済み：Task Workspace 経由の委任から返却までの一巡（2026-11-28 `cos-001-setup-doc`。記録は `.aidd/tickets/COS-001.md`）

## 関連する置き場所

| 場所 | 用途 |
| --- | --- |
| `.aidd/` | COS Memory の開発台帳・チケット・作業記録 |
| `src/cos_memory/` | COS Memory のコード |
| `src/cos_orchestrator/` | COS オーケストレーターのコード |
| `~/.cos-memory/` | COS Memory のデータ |
| `~/.cos-memory/dashboard/` | ダッシュボードの配信データ |

- ダッシュボード：tailnet の `/cos-memory` で配信
- 会話木：Orca のタイトルが `COS Orchestrator |` で始まる認定済みセッションを自動取込（全体用 `COS Orchestrator | 全体`・プロジェクト用 `COS Orchestrator | <slug>`）  SessionStart の対応記録とタイトル確認が必要  タブ名は `start` が付ける  取込の対象は現在 Claude Code のセッションだけ（`src/cos_memory/conversation/claude_sessions.py`）で 他のエージェントで起動した会話は会話木に入らない
- 会話木の詳細：`docs/memory/conversation-tree-detailed-design.md`
