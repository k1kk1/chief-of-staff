# COS オーケストレーターのセットアップと利用

**導入した `cos` コマンドで設定・プロジェクトの登録・起動・委任・返却確認まで進める**

- 手順のコマンドはすべて導入後の `cos`（実行する場所は各手順に記載 原本リポジトリのルートで実行する必要はない）
- 利用ルールの新設計：全体用は `$COS_HOME/AGENTS.md`、プロジェクト用は `$COS_HOME/projects/<slug>/AGENTS.md`（既定の COS home は `~/.cos`）
- 以下の配置・移行は承認済みの方式  エージェントが起動時の読込指示に従うかは実機未検証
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
| `cos`（引数なし）・`cos start`・`cos restart` | 端末なら `cos setup`（対話）→ 続けて起動 端末でない・`--print` は案内して終了コード 2（何も書かず 何も起動しない） | 未登録のフォルダは自動登録  未管理の配置先 `AGENTS.md` があれば対話で方式を選ぶ  非対話で未選択なら配置せず起動を止める |
| `cos setup` | 作成する | 再実行で既定を変更できる（変えた表だけを書く） |

- 「setup が済んでいる」の判定：`cos status` の「足りないもの」のうち `~/.cos/config.toml` とオーケストレーターのエージェント（`[default] agent` か `[functions.orchestrator]`）・共通ルール・COS Memory の設定の4つが無いこと
- 設定ファイルを読めない場合：`cos` も setup を始めず 案内だけを出す（直し方は「ファイルを直す」）
- `cos` と `cos start` は同じ挙動（引数なしの `cos` は `cos start`）  `--project`・`--global`・`--new` などの指定は setup の後の起動にそのまま使う
- 対話の途中で入力が終わった場合（Ctrl-D）：最初の質問より前は何も書かない それ以降は終わった段階を残し 続きは `cos` か `cos setup`

1. 取り込みを許可するプロジェクトのフォルダで `cos`（または `cos start`）を実行（setup の質問に答えると そのまま起動する 未登録のフォルダはこのとき自動で登録）  質問なしで済ませるなら `cos setup --register`（端末から `--register` なしで実行すると対話）
2. `~/.cos/config.toml`（既定のエージェント 対話では `orca agent installed` の一覧から選び Enter で Orca の既定）を作成
3. 全体用の製品ルールを COS home に配置する  既存の配置先がある場合は下記の選択と控えを確認する
4. COS Memory の `~/.cos-memory/`（DB・設定・鍵）を作成
5. 今のフォルダを `~/.cos/projects/<slug>.md` と `~/.cos-memory/config.toml` の `[[projects]]` に登録
6. `cos status` の「足りないもの」が「なし」なら完了

- 製品原本と配布コピーの同期方針は [配布用テンプレートの同期](template-sync.md) を参照
- プロジェクトの登録の連動：`cos setup` は `~/.cos/projects/` の登録をすべて COS Memory の `[[projects]]` にも登録する  ルートを含む `[[projects]]` があれば足さない  同じ ID で別のパスがあれば足さずに表示する  既存の記述は変えない
- `cos` の自動登録・`cos start --register` で登録した場合も COS Memory に登録する  `~/.cos-memory/` が無い場合は案内だけを出し 次の `cos setup` で登録する
- 非対話：`cos setup --yes`（Orca の既定のエージェント・モデルは指定なし）  別のエージェント：`cos setup --agent <ID> --model <モデルID> --effort high`  未管理の全体用 `AGENTS.md` がある場合は方式を明示しなければ停止する
- 全体用の配置だけに同意する例：`cos setup --yes --rules-choice replace` または `cos setup --yes --rules-choice append`  それぞれ置換・内容保持と参照追記を選ぶ
- 登録済みプロジェクト用の配置だけに同意する例：setup 完了後に `cos start --project <slug> --rules-choice replace` または `cos start --project <slug> --rules-choice append`  指定はそのプロジェクトの作業場所にだけ適用され、全体用の配置の同意にはならない  全体用は別途 `cos setup` で選ぶ
- 初回起動時、全体用起動の `--rules-choice` は全体用 setup にも引き継ぐ  プロジェクト用起動の選択は全体用 setup に引き継がない  setup が未完了で非対話または `--print` の場合は選択を指定しても案内して停止する
- `--print` は配置しない  同名の Orca セッションが既に開いていれば通常は配置せずそのセッションを案内する  配置を伴う新規起動が必要なら `--new` を使う
- setup はルール配置の前に設定や Memory 移行の段階を進める場合がある  未選択時もコマンド全体が無変更とは限らない
- 既存の設定ファイルは上書きしない  作り直す場合は `~/.cos/config.toml` を消してから `cos setup`
- `cos setup` の対話（端末から実行し `--yes` なしの場合）：`cos status` と同じ順に 機能ごとの LLM（オーケストレーター・委任・学習・会話木の要約 Enter で変更なし）→ プロジェクト登録（今のフォルダが未登録なら slug を入力して登録）
- 既存の設定への機能ごとの変更：`cos setup --<機能>-agent <ID>`（`--orchestrator-`・`--delegate-`・`--learn-`・`--ct-summary-` と `-model`・`-effort`）  その `[functions.<機能>]` だけを書き換え 他の行は残す  agent を変えると旧 agent の model・effort は外れる  不正な値では書き換えない
- Orca の一覧が取れない場合：「確認不能」と表示し `--agent` の指定が必要
- 設定がない・`[default] agent` がない場合：起動・委任は止まり `cos setup` か `--agent` を求める（組み込みの既定のエージェント・モデルはない）
- 設定ファイルは端末ごと  雛形は `~/.cos/config.example.toml`
- 設定の置き場所の変更：環境変数 `COS_HOME`（既定 `~/.cos`）と `COS_MEMORY_HOME`（既定 `~/.cos-memory`）
- 導入した版を更新しても 置いた共通ルールや個人設定は書き換えない  更新内容を取り込む場合は配布元と手元の差分を確認し 利用者が明示的に反映する

| 設定 | 意味 |
| --- | --- |
| `[default] agent` | 起動・委任の既定のエージェント ID（`orca agent installed` の `id`） |
| `[agents.<ID>] model`・`effort` | そのエージェントの起動時のモデルと effort（effort はモデルの指定が必要） |
| `[projects.<ID>] agent` | Task Workspace の `project_ids` がこの ID のときの委任先 |

- エージェントの決定順：コマンドの `--agent` → `[projects.<ID>]` → `[default]`
- モデル・effort の決定順：コマンドの `--model`・`--effort` → `[agents.<ID>]` → 指定なし（Orca 側の既定）

## 共通・スコープ・個人ルール

**作業場所ごとの製品ルールと個人拡張**

| ファイル | 役割 |
| --- | --- |
| `$COS_HOME/AGENTS.md` | 全体用の作業場所の製品ルール（原本 `AGENTS.global.md`） |
| `$COS_HOME/projects/<slug>/AGENTS.md` | プロジェクト用の作業場所の製品ルール（原本 `AGENTS.project.md`） |
| `$COS_HOME/AGENTS.cos.md` | 全体・プロジェクト共通の個人拡張 |
| 登録 project root の `AGENTS.cos.md` | 任意のプロジェクト用個人拡張 |
| 登録 project root の `.cos/project.toml` | プロジェクトの前提・Memory・skills の参照 |

- 製品ルールの後に COS home の個人拡張、プロジェクト用はさらに root の個人拡張を参照する  対象の開発ルールと利用者の指示が両立しない場合は確認する
- 対象 project root の `AGENTS.md` は生成・改変しない  root の `AGENTS.cos.md` も自動作成しない
- 旧 `CLAUDE.md`・`.hermes.md`・`RECOMMENDED.md`・`AGENTS.local.md` は新規生成・自動参照せず 既存ファイルは削除しない

### 既存の配置先がある場合

- 配置先の `AGENTS.md` がある場合は選択前に内容を確認する  選択前に元の `AGENTS.md` を移動・変更せず、控えも作らない  旧 `RECOMMENDED.md` や `AGENTS.local.md` を読む指示が残ると、内容保持方式では引き続き実行され得ると警告する
- 方式1：既存内容を `AGENTS.bak.md` に控え、スコープ原本で `AGENTS.md` を置換する
- 方式2：既存内容を `AGENTS.bak.md` に控え、`AGENTS.md` を保持する  原本を同じ作業場所の `AGENTS.global.md` または `AGENTS.project.md` に保存し、既存 `AGENTS.md` の末尾に自然言語の参照を追記する
- 既存の控え・スコープ名のファイル、壊れたリンク、部分失敗は勝手に上書きせず案内する  非対話では方式を推測せず、未選択なら配置を止める
- 配置と回復の間は利用者が作業場所への排他アクセスを確保する  同じファイルを他のセッションで同時編集せず、開いたままの旧ファイル記述子からも書き込まない  最終確認と置換の間の競合を自動では防げないため、控えの保護にもこの前提が必要
- 配置中断後は未管理ファイルと部分作成を区別できない場合がある  元の `AGENTS.md`・`AGENTS.bak.md`・回復領域を手動確認する  自動的な完全復旧や全ファイル無変更は保証しない
- `cos delegate` はコマンドごと廃止（`--style` を含む）  既存の `local/styles/` は保持されるが自動適用は保証されない

## 振り分け：cos と cos start

`cos`（引数なし）と `cos start` は実行した場所から開くオーケストレーターを決める（COS-008）  setup が済んでいなければ どちらも振り分けの前に setup から始める（端末でなければ止まる）

| 実行した場所 | 開くもの |
| --- | --- |
| 登録済みプロジェクトのルートの中・そのリポジトリの worktree | そのプロジェクト用（`COS Orchestrator | <slug>`） |
| `~/.cos/projects/<slug>/` | そのプロジェクト用 |
| `~/.cos` の中（それ以外） | 全体用 |
| 未登録のフォルダ | 登録の質問なしで登録し そのプロジェクト用を開く（ルール配置の選択が必要な場合を除く COS-019） |
| ホームフォルダの直下・一時フォルダ（`/tmp`・`/private/var/folders` など）・`/` | 登録せず全体用 |

- 同じタブ名のセッションが開いている場合：新しく起動せず そのセッション ID を表示
- 自動登録のルート：Git の中ならリポジトリのトップ（worktree なら本体リポジトリ） Git の外なら打ったフォルダ  slug は既定でフォルダ名（使用中なら `-2` などを付ける）  非対話でも登録する
- プロジェクト前提：ルートに `.cos/project.toml` を新規作成する  既存ファイルは旧形式・破損・未知項目を含め一切変更せず、不足は利用者に案内する  Git には `.git/info/exclude` に `.cos/`（`.cos/` が追跡下なら `.cos/project.toml`）を足して出さない  利用者の `.gitignore` は変えない
- 登録した結果：`~/.cos/projects/<slug>.md` と COS Memory の `[[projects]]`  登録したら1行で知らせ 取り消し方を併記する  2回目からは登録しない
- 目印の無い既存の登録：そのまま開き 目印を足す  目印と登録の食い違いは `cos status` に「食い違い」として出る
- 間違えて登録した：`cos project list` で確認し `cos project remove <slug>`  登録を `~/.cos/projects/.removed/` に退避し、該当する `[[projects]]` の行を外す  `.cos/project.toml`、学習済みの知識・会話、作業場所は残す  解除後は自動再登録せず、明示的な `cos start --register` で再登録する
- `cos project add`・`merge`・`access` は COS Memory の `[[projects]]` の管理（従来どおり）  `cos project remove <ID>` は登録が無い ID なら `[[projects]]` の行だけを消す
- `--print`：未登録のフォルダでは登録せず終了コード 2
- 除外の場所でも登録する：`cos start --register`（slug を変えるなら `--project <slug>`）  既存の登録は上書きしない
- 全体用：`cos start --global`  `--project <slug>` は従来どおりそのプロジェクト用
- 対象：`cos`・`cos start`・`cos restart`

### プロジェクト前提の形式

新規ファイルは `slug`・登録ルート基準の `root = "."`・空の `description`、`[memory]` の `project_id` と空の `entry`、任意の `[[skills]]` を持つ。ID は実際の Memory 登録と照合し、未登録・不明なら空にする。ファイル入口は project との一致を証明できないため設定しない。利用可能なら project scope の MCP（memory_logs・memory_view など）を使い、未設定なら確認不能とする。

```toml
slug = "example"
root = "."
description = ""
[memory]
project_id = "example"
entry = ""
[[skills]]
path = "skills/example/SKILL.md"
usage = "必要なときに読む"
```

`root` と `skills.path` の相対パスは登録ルートを基準に解決する。既存の絶対 `root` も使用できる。`skills` は表の配列で、各 `path` は登録ルートからの相対パスを推奨し、絶対パスも使用できる。`usage` は文字列。リンク解決後にルート内の通常ファイルと確認できたものだけ必要に応じて読む。外部・欠落・破損リンクは確認不能とし、明示的な確認なしに読まない。共有 skills にコピー・登録しない。TOML のコマンドは自動実行しない。欠落・破損・不足や登録との不一致は確認不能とし、既存ファイルは利用者が確認して補う。Memory の権限は既存の `memory.toml` の `[[projects]]` が正本で、TOML の参照では拡大しない。会話・知識の本文は DB に残す。

### 別のホームへの移行と Memory の照合

登録の `~/...` と新規 `root = "."` は移行先で解決できるが、Memory の `[[projects]].paths` に旧ホームの絶対パスが残っていると、新しいルートと一致しない。ID は推測で断定しない。照合不能の理由としてパス不一致や登録の曖昧さを伝え、利用者に Memory 設定の確認先を案内する。

1. 移行先の登録ルートが存在し、旧登録と同じプロジェクトか確認する。登録、`.cos/project.toml` と Memory 設定の控えを取り、設定内の ID・他の paths を確認する。
2. 利用中の Memory 設定（通常 `~/.cos/memory.toml`、`COS_MEMORY_HOME` 指定や旧形式ではその home の `config.toml`）の該当する `[[projects]].paths` を、利用者が移行先を指す `~/src/example` などに明示的に修正する。ホーム外なら移行先の絶対パスを使う。既存設定を自動変更しない。
3. 新しい環境で登録と Memory の ID・パスの一致を確認し、照合不能なら設定と対象ルートを再確認する。`cos project remove <slug>` は同じ slug の Memory 登録がルートを包含するときだけその登録を外すため、移行前のパスのままでは外れない。異なる ID の登録は自動削除しない。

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

1. `~/.cos/projects/<slug>.md` の登録を確認（`- ルート: ~/...` または絶対パスが必要。新規登録はホーム内なら `~/...`、ホーム外なら絶対パスを保存）
2. 任意の場所で `cos start --project <slug>` を実行（登録済みのルートの中なら `cos` だけでよい）
3. 作業場所 `~/.cos/projects/<slug>/` が作られ タブ名が `COS Orchestrator | <slug>` になる

- 作業場所：対象のルートではなく専用ディレクトリ  対象の開発用ルールとオーケストレーターのルールを混ぜない
- 作業場所のルール：プロジェクト用の製品原本を作業場所の `AGENTS.md` に置く  既存ファイルがある場合は上記の選択に従う
- Orca への登録：作業場所が Orca の作業場所に無ければ `orca repo add --kind folder` で一度だけ登録  `--worktree` を指定した場合は登録しない
- 最初の指示：担当範囲（ルート・`git worktree list` の worktree・そのプロジェクトの Task Workspace）・範囲外の確認ルール・そのプロジェクトの会話木の入口
- Memory 入口：登録済み ID と project scope の MCP が利用可能なら使う  ファイル入口は project との一致を証明できないため「確認不能」  ID が未登録・曖昧でも既存の COS Memory 設定がなければ Memory を使わず起動する  既存 MCP/hook の scope を確認できない・一致しない場合は起動と `--print` を止め、利用者が `memory.toml` の `[[projects]]` と作業フォルダの設定を確認する  既存設定は自動で書き換えない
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

- Claude Code などには起動時に作業場所の `AGENTS.md` を読む指示を渡す設計  実機での遵守は未検証
- 読込境界：実パスの親にある開発用ルールも読み得るため 各エージェントに投入される全プロンプトが同一とは限らない
- 過去の確認（2026-11-28）：当時の `~/.cos` で起動した Claude Code の新規セッションに COS の `AGENTS.md` が入り、ルートの `AGENTS.md` の本文は入らなかった。現在の配置では未確認
- 未確認：Pi・Codex の新規セッションでの実際のルール読込

## 登録：プロジェクト情報

1. この資料の「初回設定」と「振り分け」に従い `cos setup` または `cos` で登録する
2. `cos project list` と `~/.cos/projects/` で既存登録・対象ルートを確認する
3. 対象のルールと、作業に必要な委任先・作業ディレクトリ・起動方法・返却方法・変更範囲・承認事項を確認する
4. 実作業はオーナーの依頼を受けてから開始する

- 対象プロジェクトのルールを COS の製品ルールへコピーしない

## 委任：Pi Manager と Orca

1. 登録内容と対象の Git 差分を確認し 他の作業との担当重複を避ける
2. Goal・Context・Constraints・Done when を整理
3. 作業に応じた入口を選択し 4要素と変更可能な範囲を渡す
4. 起動後のセッションと役割を確認

**COS Memory の AIDD 開発：Pi Manager**

- 対象リポジトリのルートで `.aidd/scripts/pi-manager.sh` を実行
- 既定の指示は「再開」  引数で別の指示を渡せる
- Manager は `.aidd/README.md` の台帳と対象チケットを使って進行
- この入口を COS オーケストレーターの開発担当と同一視しない

**オーケストレーター開発・単発作業：Orca**

- 現行の Orca の委任方法と適用されるルールに従い task-brief スキルとパックの起動ルールで依頼・起動する
- このリポジトリ固有の委任・返却条件：`config/orchestrator/delegation.md`（AIDD Manager との適用範囲の区別を含む）
- `cos delegate` は引数にかかわらず廃止  旧互換入口 `python3 -m cos_orchestrator.pi_delegate` も利用しない
- 必要な作業手順や個別の条件は委任時に明示する  個人の好みは COS home の `AGENTS.cos.md` に記す  旧スタイルなどの自動適用は保証されない
- 起動結果が不明な場合：重複起動せず Orca で既存セッションを確認

## 返却確認：通知・収集・照合

1. 現行の Orca の手順で作業担当から結果を受け取る
2. 作業セッションと返却を確認し 必要に応じて COS home の `tasks/<task>/returns/` の返却ファイルを読む
3. 返却・変更・検証結果を task-brief の完了条件と照合し 未確認を区別する

- `cos collect`・`cos verify` は廃止  旧互換入口に依存しない
- 通知だけでは完了扱いにしない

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
