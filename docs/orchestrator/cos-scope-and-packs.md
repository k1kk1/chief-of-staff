# cos の範囲と拡張パック 仕様書

> **版**：v0.5（COS-020 2026-11-30：§18 プロジェクトの自動登録を確定・実装中として追加 §14.1 の入口の状態を更新）
> **更新日**：2026-11-30
> **作成日**：2026-11-29
> **決定区分**
> - 確定方針：3層・コマンドを残す基準・廃止する5つ・cos start の扱い・Orca パックの中身・返却の共通形・委任と記憶の対応付け・返却を `~/.cos/tasks/` に置く・here を機能に残す・未検証の委任の一覧の廃止（2026-11-29 オーナー承認 COS オーケストレーター経由）
> - 確定方針（COS-017）：対応エージェント（Claude Code・Codex・Pi・Hermes）・対応ツール（herdr・Orca・ターミナル起動 here）・範囲外は拡張で足し ベストエフォート（2026-11-29 オーナー決定）
> - 確定方針（COS-018）：§15 拡張の約束（置き場所・見つけ方・能力の形・共通テスト・ベストエフォートの扱い）（2026-11-29 オーナー承認）
> - 確定方針（COS-020）：§18 プロジェクトの自動登録（2026-11-29〜30 オーナー確定 実装済み COS-019 b4a2977）
> - 推奨案：パックの置き場所の細部・ファイル名・移行の手順・チケット案・§16 の同梱分の形の細部 未承認
> - 要検証：herdr パックの起動手順（herdr 0.9.5 の実機で未確認）
> **関連**：`docs/orchestrator/memory-v2.md`（AIDD-111〜118）・`docs/orchestrator/cos-command-*.md`（cos コマンドの旧設計）

**ルール配置は [セットアップ](cos-orchestrator-setup.md#共通スコープ個人ルール) を優先する**

**起動先とパックの計画は 2026-12-02 のオーナー判断で取りやめた**：`cos` は Orca・herdr を制御しない。`cos start` は起動先の選択（`--host`・設定の `host`）を持たず、ルールと記憶入口の配置 → 最初の指示の作成 → いまのターミナルでの起動だけを行う。`src/cos_command/hosts/`（Orca・here の adapter）・タブの名前付け・二重起動の判定・`[orca] stale_tab`・Orca のフォルダ登録・`cos status` の Orca 表示は削除済みで、Orca パック・herdr パック（§6〜§7・§14〜§16）と `cos start --host <名前>` は作らない。Orca・herdr ではタブ・ペインを開いてその中で `cos start` を実行し、タブ名は個別ルール（`AGENTS.cos.md`）とスクリプトで付ける。Antigravity も `cos start` の起動先（2026-12-06 オーナー指摘で「委任先専用」の制限を撤回）。以下の本文に残る `--host`・`stale_tab`・`hosts/` の記述は当時の記録である

以下は策定時の設計記録  「今」「既存」「before」は当時の状態、「after」「予定」は当時の計画であり、現行の実装や利用手順を示さない  現在の委任・返却は [セットアップと利用](cos-orchestrator-setup.md#委任pi-manager-と-orca) を参照する  廃止した CLI や旧内部 API は使わない

旧 `AGENTS.local.md` の自動参照や旧配置の記述は新設計では採用しない  個人拡張は利用者が作業場所（`~/COS/AGENTS.cos.md`・`~/COS/projects/<slug>/AGENTS.cos.md`）に任意で置く `AGENTS.cos.md` とし、project root には置かない

**cos を「記憶と設定のコマンド」に絞り 起動・委任の手順はルールとスキル Orca・herdr 固有の処理は入れ替えられるパックへ移す**

- コマンドは「エージェントの外で決まった処理をするもの」だけ（記憶・設定の書き込み・status）
- 委任の手順（依頼文・起動・返却・照合）はルールとスキル（task-brief）で行う
- 道具ごとの処理は `~/.cos/hosts/<名前>/` のパックに置き 共通ルールに製品名を書かない
- 返却はリポジトリの外の `~/.cos/tasks/<task>/returns/` のファイル 委任と記憶は作業フォルダ（cwd）で自動に結ぶ
- 既定の開き方は hook＋今のターミナル（here）で どのツールでも使える Orca・herdr はパック
- 廃止：`delegate`・`collect`・`verify`・`launch`・`hint`
- サポート範囲：エージェントは Claude Code・Codex・Pi・Hermes ツールは herdr・Orca・ターミナル起動（here） それ以外は拡張で足し 本体の保証外（§14〜§16）
- プロジェクトは `cos` を打ったフォルダのルートで自動登録（§18 実装済み COS-019）

## 1. before / after（策定当時の状態と計画）

| 項目 | before（2026-11-29 の main） | after |
| --- | --- | --- |
| コマンドの範囲 | 記憶・設定・起動・委任・返却の回収と照合・herdr 通知 | 記憶・設定の書き込み・status |
| 委任 | 当時の `cos delegate` が Task Workspace（`~/.local/share/chief-of-staff/workspaces/`）と Orca の worktree を作り `orca agent launch` で起動（`delegate.py:76` `:170`） | task-brief スキルの4要素の依頼文を 入れたパックの起動ルールで渡す |
| 返却 | 当時の `cos collect` が `orca agent read` で回収し `cos verify` が照合を記録（`task_workspace.py:387-394` `:356`） | ワーカーが `~/.cos/tasks/<task>/returns/` にファイルを置く 照合はルール Orca の `orchestration send` はパックの追加 |
| Codex の起動 | `cos launch` が知識を起動の指示へ入れて exec（`cli.py:1103`） | AIDD-118 の hook（フォルダで開けば足りる） |
| herdr 通知 | `cos hint` が hints 表へ追記（`cli.py:1327`）受信実績 0 | 廃止 |
| オーケストレーターの起動 | `cos start` が Orca のタブ一覧・フォルダ登録・タブ名の付け替えを直接呼ぶ（`cos_orchestrator/start.py:72-109`） | 既定は hook＋今のターミナルで開く（`cos start --host here` は機能） Orca・herdr で開く処理はパック |
| 道具固有の処理 | コアのコードに直書き（§7.3 の8か所） | パック（ルール文・スキル・補助コマンド） |
| 委任と記憶の対応付け | `cos delegate` の起動記録と Orca の session id で決める（`memory-v2.md` §6.9） | 取込が作業フォルダ（worktree の cwd）で自動に決める |
| 好みの値 | `~/.cos/AGENTS.local.md`・`~/.cos/local/`・`config.toml` | 変更なし（カスタム層として明示） |

## 2. 3層の定義と境目の基準

**別の道具でも要るものは機能 特定の道具が無いと意味がないものはパック 好みはカスタム（2026-11-29 オーナー承認）**

| 層 | 中身 | 置き場所 | 追跡 |
| --- | --- | --- | --- |
| cos の機能 | 記憶（取込・木・MCP・learn・知識）・入口の導入（hook）・既定の開き方（今のターミナル here）・委任の約束（依頼文の4要素・返却の共通形・照合）・登録／設定／状態 | `src/cos_memory/`・`src/cos_command/`・共通ルール `~/.cos/AGENTS.md`・`~/.cos/skills/`・委任の置き場所 `~/.cos/tasks/` | リポジトリ（`~/.cos/tasks/` は端末） |
| 拡張パック | 道具ごとの起動・返却の届け方・タブ名 同梱（Orca・herdr 保証の対象）と利用者の拡張（保証外）の2種（§16） | `~/.cos/hosts/<名前>/`（原本は `src/cos_packs/<名前>/` 推奨案） | 原本はリポジトリ 置いたものは端末 |
| カスタム | 文章の書き方・task-brief の書き癖・エージェントとモデルの選択 | `~/.cos/AGENTS.local.md`・`~/.cos/local/`（styles・skills）・`~/.cos/config.toml` の値 | 追跡外 |

境目の判定

- 別の道具（Orca なし・herdr なし・素の端末）でも要る → 機能
- 特定の道具が無いと意味がない（タブ名・`orca worktree create`・`herdr pane split`） → パック
- 人によって変わる（文体・既定のエージェント・付け替え後のタブ名の形） → カスタム
- 迷ったら機能に入れず パックかカスタムに置く（コアを小さく保つ）

## 3. コマンドを残す基準

**コマンドは「エージェントの外で 決まった処理をするもの」だけ（2026-11-29 オーナー承認）**

- エージェントの外：hook・launchd・MCP から呼ばれる エージェントがいなくても動く
- 決まった処理：同じ入力で同じ結果 判断はモデルに任せない
- 上の2つを満たさない手順（依頼文を書く・起動先を選ぶ・返却を読んで照合する）は ルールとスキルで行う

ルールとスキルで行うもの

- 委任の手順：4要素（Goal・Context・Constraints・Done when）の依頼文・起動・返却・完了条件の照合（task-brief スキル）
- 範囲外の確認：依頼が範囲の外なら着手前に1問だけ聞く
- 記憶のたどり方：推測の前に `memory_zoom` で元の発言を見る（`memory-v2.md` §7.2）

## 4. 残すコマンド

| コマンド | 区分 | コードの位置 | 残す理由 |
| --- | --- | --- | --- |
| `cos chat sync` | 記憶 | `src/cos_memory/cli.py:446`（parser `:1493`） | hook・定期実行から呼ぶ取込 |
| `cos chat view` | 記憶 | `cli.py:500`（parser `:1495`） | 入口が渡す view を決まった規則で作る |
| `cos chat mcp`（木の道具） | 記憶 | `cli.py:476`（parser `:1499`） | MCP サーバー エージェントの外で動く |
| `cos ingest` | 記憶 | `cli.py:288`（parser `:1396`） | 増分取込 |
| `cos run` | 記憶 | `cli.py:658`（parser `:1401`） | discover → ingest（`discover` `cli.py:271` は run の部品として残す） |
| `cos learn` | 記憶 | `cli.py:733`（parser `:1407`） | 毎日1回の定期実行から呼ぶ |
| `cos knowledge` | 記憶 | `cli.py:804-1053`（parser `:1421`） `reject` は `dispatcher.py:99-106` | 知識の検索・追加・取り消し（取り消しはオーナー指示時だけ） |
| `cos backup` | 記憶 | `cli.py:1170` | DB の控え |
| `cos replay` | 記憶 | `cli.py:1279`（parser `:1622`） | 生ログからの取込の見直し |
| `cos init` | 記憶 | `cli.py:171`（parser `:1371`） | DB・鍵の作成 |
| `cos hook` | 設定の書き込み | `cli.py:1130-1143`（parser `:1575`） AIDD-118 で install/status/uninstall | 入口の導入 launch の置き換え |
| `cos skills setup` | 設定の書き込み | `cli.py:1073`（parser `:1414`） | スキルを標準の読込先へ置く |
| `cos schedule` | 設定の書き込み | `cli.py:1201-1227` | launchd の登録 |
| `cos setup` | 設定の書き込み | `src/cos_command/setup.py:29` | 共通ルールの配置・関数ごとのエージェント・`--host` でパックを置く（§6.3） |
| `cos project` | 設定の書き込み | `cli.py:235`（parser `:1374`） 登録の一覧は `cos_orchestrator/projects.py:132` | プロジェクトの登録とログの範囲 |
| `cos status` | 状態 | `src/cos_orchestrator/status.py:297` `--ingest` は `cli.py:1350` | 設定・取込の状態を読むだけ |
| `cos start` / `restart` | 機能（here）＋パック（orca・herdr） | `src/cos_command/start.py:79` `dispatcher.py:85-89`・`src/cos_command/hosts/here.py` | Orca・herdr を使わない利用者が1コマンドで開く既定の手段（`--host here` hook とあわせて どのツールでも使える） `--host orca|herdr` は入れたパックの補助を呼ぶ（§7） |

本書で扱わないコマンド（`memory-v2.md` の側で整理）

- `cos ct`（`cli.py:308-856`）・`cos triage`（`cli.py:684`）・`cos knowledge reject`（judge-reject `cli.py:1256`）：会話木 v0.x と digest の廃止に合わせて AIDD-115・116 で扱う

## 5. 廃止するコマンド

**実運用で使われていないか 別の仕組みで置き換わったもの（2026-11-29 オーナー承認）**

| コマンド | コードの位置 | 廃止の理由 | 置き換え |
| --- | --- | --- | --- |
| `cos delegate` | 当時の `src/cos_command/dispatcher.py:13` `:21` `:95-97`・`src/cos_orchestrator/__main__.py:9` `:18-20`・`src/cos_orchestrator/delegate.py:76`・`pi_delegate.py:9`・`task_workspace.py:80` `:152` `:262` | 実運用で未使用 オーケストレーターはルールと `orca` CLI で委任している | task-brief スキル＋パックの起動ルール |
| `cos collect` | `src/cos_orchestrator/pi_task_return.py:11` `:30-31`・`task_workspace.py:387-394`（`collect_pi_return` `orca agent read`） | 実運用で未使用 Orca 前提 | `~/.cos/tasks/<task>/returns/` のファイルを読む（§8） |
| `cos verify` | `pi_task_return.py:33`・`task_workspace.py:356`（`verify_return`） | 実運用で未使用 照合はモデルの判断 | task-brief の完了時の照合（ルール） |
| `cos launch` | `dispatcher.py:20` `:79-84`・`src/cos_memory/cli.py:1103`（`cmd_start`）・parser `:1563` | 起動の指示へ知識を入れる方式 hook で置き換わる | AIDD-118 の `cos hook install codex` |
| `cos hint` | `cli.py:1327`（parser `:1606`）・`dispatcher.py:11`・追記 `store/db.py` `append_hint`・読む側 `store/digests.py:53` | herdr 通知の受信実績 0 読む側の digest も AIDD-116 で廃止 | なし |

廃止に伴って外すもの

- `background` ホスト：`src/cos_command/hosts/background.py`（委任専用）・`src/cos_command/config.py:11` の `[delegate]` の host
- 未検証の委任の一覧：`src/cos_command/start.py:34`（`pending_delegations` は `cos delegate` の起動記録 `task/launches/` を読む）・`compose_prompt` `:59` での差し込み 代わりの表示は作らない（2026-11-29 オーナー決定）
- 委任用の関数の設定：`config.toml` の `[functions.delegate]` は読み飛ばす（§10）

## 6. パックの形

### 6.1 置き場所と中身

**1つの道具＝1つのパック `~/.cos/hosts/<名前>/` に置き 入れ替えはフォルダの差し替えで済む（推奨案）**

```
~/.cos/hosts/<名前>/
  AGENTS.md      起動ルール（ワーカーの起動・返却の届け方・タブ名）
  pack.toml      名前・版・必要な CLI（例 orca）・補助コマンドの一覧
  skills/        道具を使う手順のスキル（任意）
  bin/           補助コマンド（任意 決まった処理だけ）
```

- 原本：`src/cos_packs/<名前>/`（リポジトリで追跡 推奨案）
- 置いたもの：端末ごと 追跡外
- 複数のパックを同時に置いてよい どれを使うかは開いた場所で決まる（Orca の中なら Orca パック）
- 同梱パック（Orca・herdr）と利用者の拡張は同じ形 違いは保証だけ（§15・§16）

### 6.2 共通ルールとの関係

- 共通ルール `~/.cos/AGENTS.md` は製品名を出さず 次の1行だけを書く
  - 「ワーカーの起動と返却の届け方は 入れたパックの起動ルール（`~/.cos/hosts/*/AGENTS.md`）に従う」
- 委任の約束（4要素・返却の共通形・照合）は共通ルールとスキルに置き パックは上書きしない パックは届け方を足すだけ
- カスタム `~/.cos/AGENTS.local.md` はパックより後に読み 好みだけを上書きする
- 読む順：共通ルール → パックの起動ルール → `AGENTS.local.md`

### 6.3 入れ方

- `cos setup --host <名前>`：原本を `~/.cos/hosts/<名前>/` へ置く 既にあるファイルは残す（`projects.place_rules` `src/cos_orchestrator/projects.py:149` と同じ規則）
- `cos setup --host <名前> --remove`：そのパックのフォルダだけを消す（確認つき）
- `cos status`：置いたパックと `pack.toml` が求める CLI の有無を表示する
- `cos setup`（引数なし）：`orca` が PATH にあれば Orca パックを入れるかを1問だけ聞く

## 7. Orca パックと herdr パック

- どちらも本体が保守する同梱の対応ツール（§16 2026-11-29 オーナー決定） 利用者が足すツールは同じ形の拡張（§15）

### 7.1 Orca パックの中身

**Orca でワーカーを起動し 返却を届ける手順と その近道の `cos start`（2026-11-29 オーナー承認）**

| 中身 | 形 | 今のコード（移す元） |
| --- | --- | --- |
| 子ワークスペースでワーカーを起動 | 起動ルール：`orca worktree create` → そのフォルダで `orca agent launch` | `task_workspace.py:200`・`delegate.py:170` |
| タブ名の役割接頭辞 | 起動ルール：`COS Orchestrator \| <範囲>`・`Pi Manager N`・`Worker \| <件名>` | `cos_orchestrator/start.py:111`（`project_title`） |
| 開き直し時の古いタブの付け替え | 補助コマンド（`[orca] stale_tab` の値で改名） | `cos_orchestrator/start.py:140-171`（`stale_name`・`retire_stale`）・`config.py:51-54` `:88` |
| 返却の追加の届け方 | 起動ルール：`~/.cos/tasks/<task>/returns/` に書いた後 `orca orchestration send --type status` で知らせる | なし（今はルールだけ） |
| `cos start --host orca` | 補助コマンド（Orca のタブを開き 名前を付ける here は機能に残る） | `src/cos_command/start.py:79-227`・`cos_orchestrator/start.py:72`（`rename_tab`）`:83`（`sessions`）`:96`（`ensure_orca_folder`） |
| 開いているタブの表示 | `cos status` へ渡す補助 | `status.py:243-249` |
| 使えるエージェントの一覧 | `cos setup` へ渡す補助 | `cos_orchestrator/setup.py:16-19`（`installed_agents`） |
| 定期実行の結果 | `cos status` へ渡す補助 | `projects.py:292-294`（`automation_runs`） |
| Orca の起動・読込・改名 | 補助（上の補助コマンドが使う） | `src/cos_command/hosts/orca.py` |

コアに残る判断

- `cos setup` の使えるエージェント：パックが無ければ `--agent` で指定する（今の「確認不能」の扱い `cos_orchestrator/setup.py:93` と同じ）
- `cos status` の Orca の行：パックが無ければ行を出さない

### 7.2 herdr パックの中身

**herdr のペインでワーカーを起動する手順だけ（要検証 herdr 0.9.5 の Pi では未確認）**

| 中身 | 形 | 今のコード（移す元） |
| --- | --- | --- |
| ペインでワーカーを起動 | 起動ルール：`herdr pane split` → `agent start` → `agent prompt` | `src/cos_command/hosts/herdr.py:24-59` |
| エージェントの種類の対応 | `pack.toml` の表 | `src/cos_command/agents.py:19-20` `:92-96`（`herdr_kind`） |
| 返却 | 共通形（`~/.cos/tasks/<task>/returns/`）だけ herdr 固有の通知は持たない | なし（`cos hint` は廃止） |

### 7.3 コアから外す Orca・herdr の直接呼び出し

- `src/cos_orchestrator/start.py:72`・`:83`・`:96`・`:149`
- `src/cos_orchestrator/delegate.py:170`（delegate ごと廃止）
- `src/cos_orchestrator/task_workspace.py:200`・`:394`（委任・回収ごと廃止）
- `src/cos_orchestrator/setup.py:19`
- `src/cos_orchestrator/projects.py:294`
- `src/cos_command/start.py:131-158`・`:213`
- `src/cos_command/hosts/{orca,herdr}.py`（パックの補助へ）
- `src/cos_command/hosts/here.py` は外さない：今のターミナルで開く既定の手段として機能に残す（2026-11-29 オーナー決定）

## 8. 返却の共通形

**ワーカーはリポジトリの外の `~/.cos/tasks/<task>/returns/` にファイルを1つ置く Orca のメッセージはパックの追加（2026-11-29 オーナー決定）**

- 作業フォルダ：ワーカーが開くフォルダ（委任ごとの worktree の cwd） 返却は置かない
- 委任の置き場所（Task Workspace）：`~/.cos/tasks/<task>/`（`~/.cos` は M2-5 で普通のフォルダ） リポジトリの外なので Git の扱いは要らない worktree の `info/exclude` は使わない
  - `task.md`：依頼文（4要素と `作業フォルダ:` の行）
  - `returns/<YYYYMMDD-HHMM>-<件名>.md`：返却（推奨案のファイル名）
- `<task>`：委任ごとの名前（例 `cos-015-scope` worktree の名前と同じにする 推奨案）
- 作るのは委任する側（task-brief スキルの手順 フォルダとファイルを置くだけでコマンドは要らない）
- 中身（task-brief の返却の形 1行1項目）

```
結論:
完了条件: 1 済 / 2 済 / 3 未（理由）
ブランチとコミット:
未検証:
オーナーに決めてほしいこと:
```

- 照合：委任した側が `~/.cos/tasks/<task>/returns/` を読み 依頼文の Done when と1件ずつ照らす（task-brief の完了時の照合）
- パックの追加：Orca は `orca orchestration send` で届いたことを知らせる 本文は同じファイル（`--body-file`）

## 9. 委任と記憶の対応付け

**取込が作業フォルダ（worktree の cwd）で委任の葉とワーカーの log を結ぶ Orca のセッション ID には頼らない（2026-11-29 オーナー承認）**

決め方（自動 モデルなし）

1. 依頼文に `作業フォルダ: <絶対パス>` と `委任: ~/.cos/tasks/<task>` の2行を必ず入れる（task-brief の書式）
2. 取込（`cos chat sync`）が委任元の葉からその行を拾う
3. 原ログの cwd が同じパス（またはその下）のセッションを委任先の log とする 同じフォルダの再開・複数セッションはすべて結ぶ
4. 返却の葉は `~/.cos/tasks/<task>/returns/` のパスから `<task>` の `task.md` の作業フォルダを引き 同じ log へ結ぶ
5. 依頼文に行が無い・cwd が一致しない参照は `unlinked` のまま 次の取込で再判定する

`memory-v2.md` との関係

- §6.9 の手順1・2・4（`cos delegate` の起動記録と Orca の session id）を本節の手順へ置き換える
- §6.2 の「曖昧な cwd から自動リンクしない」は維持する 委任ごとの worktree は1つの委任にだけ対応するため曖昧に当たらない プロジェクトの本体のフォルダ（複数の委任が共有）は対応付けに使わない
- 参照の表（`refs`）と道具での移り方は変えない

## 10. 移行

廃止コマンドの扱い

- 1版だけ残して警告：`cos delegate|collect|verify|launch|hint` は「廃止 代わりは …」を stderr に出して終了コード 2 を返す 次の版で名前ごと消す
- `cos launch` の代わり：`cos hook install codex`（AIDD-118）
- `python3 -m cos_orchestrator.pi_delegate`（`pi_delegate.py`）も同じ警告

既存の設定（`~/.cos/config.toml`）の互換

- `[orca] stale_tab`：そのまま読む（Orca パックの補助コマンドが使う）
- `[start] host`・`[default]` の host：`here` は機能のまま `orca` は Orca パック `herdr` は herdr パック（パックが無ければ here で開くと案内）
- `[delegate]`・`[functions.delegate]`：読み飛ばして警告 消さない
- `[functions.orchestrator]` などその他の値：変更なし

`~/.cos` の互換

- `~/.cos/AGENTS.md`：既存のファイルは上書きしない（`place_rules` の規則） 新しい1行（§6.2）は `cos setup` が差分として示し 置き換えはオーナーが行う
- `~/.cos/AGENTS.local.md`・`~/.cos/local/`・`~/.cos/projects/`・`~/.cos/state/`：変更なし
- `~/.cos/hosts/`：新設 無ければ `cos start` は here で開く
- `~/.cos/tasks/`：新設（Task Workspace の新しい置き場所 M2-5 で `~/.cos` が普通のフォルダになった後）
- 既存の Task Workspace（`~/.local/share/chief-of-staff/workspaces/` `task_workspace.py:66`）：消さない 新規は作らない 移さない 中の `task/returns/` は読める（`CHIEF_OF_STAFF_WORKSPACE_ROOT` の上書きも廃止）

## 11. オーナー決定（2026-11-29）

| 項目 | 決定 |
| --- | --- |
| 返却の置き場所 | リポジトリの外の隠しフォルダ `~/.cos/tasks/<task>/returns/` worktree の `info/exclude` は使わない Task Workspace も `~/.cos/tasks/` に寄せる（§8） |
| here（今のターミナルで開く） | 廃止しない Orca・herdr を使わない利用者が1コマンドで開く手段として機能の層に残す hook とあわせ どのツールでも使える既定の開き方 Orca・herdr はパック |
| 未検証の委任の一覧 | 廃止（delegate・collect・verify とあわせて） 代わりの表示も作らない |

## 12. AIDD-111〜118 との重なり

| チケット | 重なり | 扱い |
| --- | --- | --- |
| AIDD-111（取込・委任参照 DONE） | 委任参照を起動記録と session id で決めている | S-4 で cwd に置き換える |
| AIDD-113（MCP DONE） | `cos chat mcp` を残すコマンドに含める | 変更なし |
| AIDD-114（毎ターンの入口 READY） | `src/cos_orchestrator/start.py` を編集する | S-2 は AIDD-114 の後 |
| AIDD-115（DB の移行 BACKLOG） | `cos setup` と `config.py` を編集する `hints` の表の破棄 `~/.cos` を普通のフォルダにする | S-1・S-2 と `src/cos_command/setup.py` を同時に編集しない `hints` の破棄は AIDD-115 の migrate に渡す `~/.cos/tasks/` は AIDD-115 の後 |
| AIDD-116（learn の入力 IN_PROGRESS） | digest の廃止で `hint` の読む側（`store/digests.py:53`）が消える | S-1 は AIDD-116 の後 |
| AIDD-117（cos に統一 DONE） | 入口の dispatcher | 変更なし S-1 が dispatcher を編集 |
| AIDD-118（普段のセッションの hook BACKLOG） | `cos launch` の置き換え | S-1 の launch の廃止は AIDD-118 の後 |

## 13. AIDD チケット案

| 案 | 題名（利用者の操作） | 所有ファイル | 依存 |
| --- | --- | --- | --- |
| S-1 | `cos delegate` などの廃止コマンドを打つと代わりの手順が案内される | `src/cos_command/dispatcher.py`・`src/cos_orchestrator/{__main__,delegate,pi_delegate,pi_task_return}.py`・`src/cos_memory/cli.py` の launch・hint の部分・`tests/orchestrator/test_retired_commands.py` | AIDD-116（hint の読む側）・AIDD-118（launch の置き換え） |
| S-2 | `cos setup --host orca` で Orca パックが入り `cos start` がそれを使う | `src/cos_packs/orca/**`・`src/cos_command/{start,setup}.py`・`src/cos_command/hosts/`・`src/cos_orchestrator/{start,setup}.py`・`tests/orchestrator/test_packs.py` | AIDD-114（`cos_orchestrator/start.py`）・AIDD-115（`cos_command/setup.py`） |
| S-3 | 共通ルールと task-brief スキルだけで委任し `~/.cos/tasks/<task>/returns/` で返却を受け取れる | `src/cos_orchestrator/home/AGENTS.md`・`src/cos_orchestrator/home/skills/task-brief/**`・`src/cos_packs/herdr/**`・`docs/orchestrator/cos-orchestrator-setup.md` | S-2（パックの読む順）・AIDD-115（`~/.cos` が普通のフォルダ） |
| S-4 | `cos chat sync` で委任とワーカーの記憶が作業フォルダで結ばれる | `src/cos_memory/chat/links.py`・`tests/memory/test_chat_links.py`・fixtures | AIDD-115（`refs` の schema を変えない範囲で並列可） |
| S-5 | `cos status` で同梱と拡張（保証外）が分かれて表示され 拡張が失敗しても取込と起動が続く | `src/cos_orchestrator/status.py`・`src/cos_command/extensions.py`（新規）・`src/cos_memory/chat/ingest.py` の拡張の読込部分・`tests/contract/**` | S-2（パックの形）・S-4（`chat/ingest.py` を同時に編集しない） |

受け入れ条件

S-1

1. 一時 HOME で `cos delegate x; echo $?` が 2 で stderr に「廃止」と代わりのコマンドが出る（collect・verify・launch・hint も同じ）
2. `cos --help` に5つの名前が出ない
3. `PYTHONPATH=src python3 -m unittest tests.orchestrator.test_retired_commands` が成功

S-2

1. 一時 HOME で `cos setup --host orca --yes` の後 `test -f $HOME/.cos/hosts/orca/AGENTS.md` が成功し 既存のファイルは変わらない
2. `grep -rn '"orca"' src/cos_orchestrator src/cos_command --include=*.py` が `hosts` とパックの補助以外で 0 件
3. Mock の `orca` で `cos start --print` が今と同じ起動の引数とタブ名を出し パックが無い一時 HOME では `cos start --host here --print` が成功する（`tests.orchestrator.test_packs`）

S-3

1. `grep -c "orca\|herdr\|Orca" src/cos_orchestrator/home/AGENTS.md` が 0
2. `test -f src/cos_orchestrator/home/skills/task-brief/SKILL.md` が成功し `作業フォルダ:`・`~/.cos/tasks/` と返却の形（§8）を含む
3. `grep -c "cos delegate\|cos collect\|cos verify" docs/orchestrator/cos-orchestrator-setup.md src/cos_orchestrator/home/AGENTS.md` が 0

S-4

1. 合成ログ（委任元の葉に `作業フォルダ: /tmp/w1` ワーカーの cwd が `/tmp/w1`）と一時 HOME の `~/.cos/tasks/t1/returns/` で 委任と返却の `refs` が `linked` になる
2. cwd がプロジェクトの本体のフォルダのワーカーは `unlinked` のまま
3. `PYTHONPATH=src python3 -m unittest tests.memory.test_chat_links` が成功

S-5

1. 一時 HOME の `~/.cos/agents/x/`（`bin/read-log` が終了コード 1）で `cos chat sync` が成功し 同梱 4種の取込件数が変わらない
2. 同じ一時 HOME で `cos status` に「拡張（保証外）」の節と `x` の直近の失敗が出る
3. `PYTHONPATH=src python3 -m unittest tests.contract.test_agent_ext tests.contract.test_host_ext` が同梱分で成功

## 14. サポート範囲

**本体が保証するのは 4つのエージェントと 3つのツールだけ それ以外は拡張で足し ベストエフォート（2026-11-29 オーナー決定）**

- 対応エージェント：Claude Code・Codex・Pi・Hermes
- 対応ツール（セッションを開く道具）：herdr・Orca・ターミナル起動（`cos start --host here`）
- 範囲外のエージェント・ツール：§15 の約束で拡張として足す 動かなくても本体の不具合として扱わない
- 対応の範囲は「同梱の実装を本体が保守する」の意味 各マスの動作の確認状況は下の表の印で示す

表の印

- 今：2026-11-29 の main で動く（合成データ・Mock での確認を含む） 毎ターンの入口と道具の列は 2026-11-30 の main（AIDD-114・118 DONE）
- 予定：チケットで作る（AIDD-111〜118 は `docs/orchestrator/memory-v2.md` S-1〜S-4 は §13）
- 未検証：仕組みの有無・形が確認できていない 確認までは作らない・約束しない
- 対象外：その組み合わせでは意味を持たない

### 14.1 エージェント × 機能

| エージェント | 会話の取り込み | 知識の受け渡し | 毎ターンの入口 | 道具（MCP） | 起動 |
| --- | --- | --- | --- | --- | --- |
| Claude Code | 今（`cos chat sync` AIDD-111 `cos ingest` も可） | 今（`cos hook install claude` の SessionStart） | 今（AIDD-114 作業フォルダの `.claude/settings.local.json`・AIDD-118 普段のセッション 実機は未検証） | 今（AIDD-114 作業フォルダの `.mcp.json` 初回に承認 サーバーは AIDD-113） | 今（`src/cos_command/agents.py:53`） |
| Codex | 今（`cos chat sync` AIDD-111 `cos ingest` も可） | 今（`cos launch` の起動の指示）→ 予定（AIDD-118 `cos hook install codex` launch は S-1 で廃止） | 今（AIDD-114 作業フォルダの `.codex/hooks.json` 信頼を確認できるまで旧入口 実機は未検証 `memory-v2.md` §6.6） | 今（AIDD-114 作業フォルダの `.codex/config.toml` 出力の上限は未検証） | 今（`agents.py:48`） |
| Pi | 今（`~/.pi/agent/sessions/` を `cos chat sync` が探す AIDD-111） | 今（AIDD-114 Pi 拡張 `src/cos_memory/chat/cos-memory.ts`・AIDD-118 `cos hook install pi`） | 今（AIDD-114 作業フォルダの `.pi/settings.json` の拡張の `context` 実機は未検証） | 今（AIDD-114 作業フォルダの `.pi/mcp.json` 道具名は `-` を `_` へ置換 `memory-v2.md` §7.1） | 今（`agents.py:58`） |
| Hermes | 今（`~/.hermes/state.db` の新しいセッション AIDD-111 旧会話は取り込まない） | 未検証（受け渡しの仕組みが未確認） | 未検証（入口の仕組みが未確認 `memory-v2.md` §6.6 は作らないとしている） | 未検証（MCP クライアントの有無と設定方法が未確認） | 今（`agents.py:63` `--help` での確認だけ 実起動は未検証） |

- 実ログでの取込は 4種とも未検証（AIDD-111 は合成ログで確認）
- 毎ターンの入口と道具（MCP）の「今」は合成環境での確認 実機の hook・エージェントでは未検証（AIDD-114・118 の結果）
- herdr での起動は Codex だけ（`agents.py` の `herdr_kind` Claude Code・Pi・Hermes は herdr の種類が未確認）

### 14.2 ツール × 機能

| ツール | 起動 | タブ名 | 作業場所 | 返却 |
| --- | --- | --- | --- | --- |
| Orca | 今（`cos start --host orca` `src/cos_command/hosts/orca.py`）→ 予定（S-2 で同梱パックへ） | 今（`COS Orchestrator \| <範囲>` `cos_orchestrator/start.py:72` 古いタブの付け替え `[orca] stale_tab`）→ 予定（S-2） | 今（`cos delegate` の worktree）→ 予定（S-3 起動ルールの `orca worktree create`） | 今（`orca orchestration send` ルールだけ）→ 予定（S-3 `~/.cos/tasks/<task>/returns/` に置き send で知らせる） |
| herdr | 未検証（`hosts/herdr.py` は `herdr --skill` 0.9.5 の記述だけ 実機未確認）→ 予定（S-2・S-3 で同梱パックへ） | 未検証（改名の引数が未確認 今は改名を拒否 `hosts/herdr.py:70`） | 未検証（`pane split --cwd` で今のフォルダの横に開く 実機未確認） | 予定（S-3 共通形だけ herdr 固有の通知は持たない） |
| ターミナル起動（here） | 今（`src/cos_command/hosts/here.py`） | 対象外（タブを持たない） | 今（今のフォルダで開く） | 予定（S-3 共通形） |

- here は機能の層に残す（§11） 本体の保証の対象で パックの形にはしない
- 返却の共通形（§8）はツールに依らない ツールは届いたことを知らせる手段だけを足す

## 15. 拡張の約束

**範囲外のエージェント・ツールは 決まった置き場所に決まった能力を置けば本体が見つけて使う 失敗しても本体は止まらない（2026-11-29 オーナー承認）**

### 15.1 エージェント拡張とツール拡張

| 項目 | エージェント拡張 | ツール拡張 |
| --- | --- | --- |
| 足すもの | 新しいエージェント（例 Gemini CLI） | 新しいセッションを開く道具（例 tmux・Zellij） |
| 置き場所 | `~/.cos/agents/<名前>/`（`agent.toml`・`bin/`・`fixtures/`） | `~/.cos/hosts/<名前>/`（`pack.toml`・`AGENTS.md`・`skills/`・`bin/` §6.1 と同じ） |
| 見つけ方 | `cos` が実行のたびに `~/.cos/agents/*/agent.toml` を読む | `cos` が実行のたびに `~/.cos/hosts/*/pack.toml` を読む |
| 同梱と同じ名前 | 読まない（`cos status` に「同梱と重複」と出す） | 読まない（同じ扱い） |
| 必須の能力 | 起動の引数・原ログの読み取り | 起動ルール（`AGENTS.md`）・`pack.toml` の名前・版・必要な CLI |
| 任意の能力 | 入口の導入・道具（MCP）の接続 | 起動の補助（`cos start --host <名前>`）・タブ名・作業場所の作成・返却の知らせ・`cos status` の行 |
| 共通テスト | `tests/contract/test_agent_ext.py`（§15.4） | `tests/contract/test_host_ext.py`（§15.4） |
| 入れ方 | フォルダを置く（`cos setup` は置かない） | `cos setup --host <名前>`（§6.3）かフォルダを置く |

- 能力は `agent.toml`・`pack.toml` の `[capabilities]` に宣言する 宣言の無い能力は呼ばない
- 拡張は共通ルール `~/.cos/AGENTS.md` と委任の約束（4要素・返却の共通形・照合）を上書きしない

### 15.2 エージェント拡張の能力

| 能力 | 区分 | 形 | 本体の使い方 |
| --- | --- | --- | --- |
| 起動の引数 | 必須 | `agent.toml` の `[launch]`：`interactive`・`oneshot` の引数の並び（`{model}`・`{effort}`・`{prompt}` を置換） | `cos start` と各ツールが `agents.py` の同梱分と同じ形で使う |
| 原ログの読み取り | 必須 | `[logs]` の `glob`（原ログの場所）と `bin/read-log <path>`：標準出力へ1行1発言の JSONL（`session`・`seq`・`role`・`text`・`ts`・`cwd`） | `cos chat sync` が秘匿化してから取り込む 原ログは読み取り専用 |
| 入口の導入 | 任意 | `bin/entry install\|status\|uninstall [--project-dir]` | `cos hook <動作> <名前>` が呼ぶ（AIDD-118 と同じ動作名） |
| 道具（MCP）の接続 | 任意 | `[mcp]` に設定ファイルの書き方（起動時の引数か設定ファイルのパス） | 入口の導入・起動時に `cos-memory` サーバーを渡す |

- 起動の引数で `-` で始まる依頼文を渡せない形は拒否する（`agents.py:41` と同じ規則）
- 秘匿化・project の範囲・取込の冪等は本体が行う 拡張は原ログを JSONL にするだけ

### 15.3 ツール拡張の能力

| 能力 | 区分 | 形 | 本体の使い方 |
| --- | --- | --- | --- |
| 起動ルール | 必須 | `AGENTS.md`（ワーカーの起動・返却の届け方） | 共通ルールの後に読む（§6.2） |
| `pack.toml` | 必須 | 名前・版・必要な CLI・`[capabilities]` | `cos status` が表示 必要な CLI が無ければ使わない |
| 起動の補助 | 任意 | `bin/start --agent <a> --cwd <d> --title <t> [--print]`：`--print` は起動せずに引数を出す | `cos start --host <名前>` が呼ぶ |
| タブ名 | 任意 | `bin/rename <session> <title>` | `cos start` が起動の後に呼ぶ 失敗しても起動は取り消さず 名前が付かなかったことを出す（今の扱い `cos_command/start.py:220-225`） |
| 作業場所の作成 | 任意 | 起動ルールに手順を書く（例 `orca worktree create`） | 委任する側のエージェントが読む |
| 返却の知らせ | 任意 | 起動ルールに手順を書く 本文は `returns/` のファイル | 照合は `returns/` のファイルで行う 知らせが無くても照合できる |
| `cos status` の行 | 任意 | `bin/status`：1行の表示 | `cos status` の拡張の節に出す |

### 15.4 共通テスト

**同梱と拡張に同じ検査を当てる 同梱は `./check.sh` で毎回 拡張は利用者が置いた後に1回**

- 実行：`PYTHONPATH=src python3 -m unittest tests.contract.test_agent_ext tests.contract.test_host_ext`
- 対象：既定は同梱分 `COS_EXT_DIR=<dir>` を付けるとそのフォルダの拡張
- エージェント拡張の検査
  - `agent.toml` が読め 必須の能力を宣言している
  - `[launch]` の置換の結果が引数の並びになり `-` で始まる依頼文を拒否する
  - `bin/read-log` が `fixtures/` の見本から決まった JSONL を出し 2回目も同じ結果（冪等）
- ツール拡張の検査
  - `pack.toml` が読め `AGENTS.md` がある
  - `AGENTS.md` が返却の置き場所（`~/.cos/tasks/<task>/returns/`）を別の場所に変えていない
  - 起動の補助を宣言していれば Mock の CLI で `bin/start --print` が終了コード 0 で引数を出す
- 本物のエージェント・ツールは起動しない（Mock だけ）

### 15.5 ベストエフォートの扱い

**拡張は本体の保証外 失敗は記録して飛ばし 本体の動きを止めない**

- `cos status`：「拡張（保証外）」の節に 名前・版・種類・宣言した能力・必要な CLI の有無・直近の失敗を出す 同梱分は「同梱」の節
- 取込：`bin/read-log` の失敗・時間切れ（取込の時間予算 `sync` の `time_budget_seconds` の中）・不正な行は その拡張だけを飛ばし `cos status` に記録 ほかのエージェントの取込は続ける
- 入口：拡張の hook が失敗したら何も渡さず終了コード 0（エージェントの起動を止めない）
- 起動：`cos start --host <拡張>` が失敗したら原因を出して止まる here での開き方を案内する 自動で別のツールへ切り替えない
- 不具合の扱い：拡張の失敗は本体のチケットにしない 共通テストの不足・本体の約束の誤りだけを本体の改善にする

## 16. 同梱の対応ツールとエージェント

**Orca・herdr・here と 4つのエージェントは本体が保守する同梱分 拡張の約束と同じ形で作り 保証の対象にする（2026-11-29 オーナー決定 形の細部は推奨案）**

| 同梱分 | 形 | 原本 | 保証 |
| --- | --- | --- | --- |
| Orca | ツール拡張と同じ形のパック | `src/cos_packs/orca/`（S-2） | 本体の保守 共通テストを `./check.sh` で毎回 |
| herdr | ツール拡張と同じ形のパック | `src/cos_packs/herdr/`（S-3） | 本体の保守 起動手順は実機で未検証（§17） |
| here | 機能の層のまま（§11） | `src/cos_command/hosts/here.py` | 本体の保守 パックにしない |
| Claude Code・Codex・Pi・Hermes | エージェント拡張と同じ能力の区分（起動の引数・原ログの読み取り・入口・MCP） | `src/cos_command/agents.py`・`src/cos_memory/chat/ingest.py`（今の位置のまま） | 本体の保守 未検証のマス（§14.1）は確認まで約束しない |

- 同梱と拡張の違いは保証だけ 置き場所の読み方・能力の宣言・共通テストは同じ
- 同梱分の失敗は本体の不具合（チケットにする） 拡張の失敗は本体の不具合にしない（§15.5）
- 同梱のエージェントは今の Python の実装のまま `agent.toml` を作らない 共通テストは同梱分を同じ能力の区分で検査する（推奨案）
- `cos setup --host orca|herdr` は同梱パックを置く 利用者の拡張は置かない

## 17. 未検証

- Hermes の知識の受け渡し・毎ターンの入口・MCP の接続（§14.1）
- herdr の起動・タブ名・作業場所（§14.2）と Claude Code・Pi・Hermes の herdr での種類
- Codex の MCP の出力の上限（`memory-v2.md` §15 `-c` での追加は作業フォルダの設定へ替えたので使わない）
- 4種の原ログでの取込（合成ログだけで確認）
- herdr パックの起動手順（herdr 0.9.5 の Pi では未確認 `hosts/herdr.py` の `herdr --skill` の記述だけ）
- Claude Code・Codex・Pi の原ログが cwd を常に持つか（Pi は `~/.pi/agent/sessions/<cwd を変換した名前>/` で確認済み Codex・Claude Code は `memory-v2.md` §8 の記述だけ）
- 作業フォルダの設定での実機の hook・エージェントの動作（§14.1）

## 18. プロジェクトの自動登録

**`cos` を打ったプロジェクトのルートを自動で登録し 目印のファイルを置く（2026-11-29〜30 オーナー確定 実装済み COS-019 b4a2977）**

状態

- 実装中：ブランチ `k1kk1/cos-019-autoregister`（2026-11-30 時点で未コミット main へ未統合）
- 以下の動作は COS-019（main 統合済み b4a2977 `src/cos_orchestrator/projects.py`・`src/cos_command/project.py`）で確認した内容

登録

- 対象：`cos` を打ったプロジェクトのルート
- 目印：`<ルート>/.cos/project.toml`（slug を書く）
- Git の扱い：`.git/info/exclude` に目印を足す `.gitignore` は変えない
- 除外する場所：`/`・ホームフォルダ・`~/.cos`・一時フォルダ これらで打つと全体用で開く

削除

- `cos project list`：登録・目印・COS Memory の `[[projects]]` を一覧する
- `cos project remove`：目印・登録・`[[projects]]` の項目と 足した exclude の行を消す
- 学習済みの知識と取り込んだ会話の記録は残す

既に反映済みの確定事項（本版では変更なし）

- here を機能に残す（§7.3・§11）
- 返却の置き場所 `~/.cos/tasks/<task>/returns/`（§8・§11）
- 未検証の委任の一覧の廃止（§5・§11）
