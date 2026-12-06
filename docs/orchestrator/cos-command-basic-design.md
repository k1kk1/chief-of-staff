# COS コマンドとオーケストレーター 基本設計

> **位置づけ**：`cos` コマンドとオーケストレーターの基本設計（8 コア機能・単一仕様・未検証事項は末尾に記す）

**`cos` を入口に 8 つのコア機能で全体またはプロジェクトの作業場所を開き 作業依頼と会話の知識を利用する**

- 要件の正本：[製品要件](../requirements.md)・[COS コマンド要件](cos-command-requirements.md)
- 設定例と手順：[セットアップと利用](cos-orchestrator-setup.md)

## 構成と責務

| 構成 | 責務 |
| --- | --- |
| `cos`・`src/cos_command/` | 8 コアコマンドの引数振り分け・起動・状態確認・Memory 呼び出し |
| `src/cos_orchestrator/` | スコープ解決・単一仕様のルール配置・起動文脈・状態の組み立て |
| 製品ルール・個別ルール・スキル | 依頼の整理（4要素）・作業担当への受け渡し・返却の照合 |
| COS Memory (`src/cos_memory/`) | 会話の取込・秘匿化・二分木と view・MCP・学習と知識管理・hook/schedule/backup |
| 起動先 | `cos start` を実行したターミナル（エージェント CLI を前面で実行） |

- コードの役割：設定読込・スコープ解決・単一仕様のルール配置・起動・DB 管理などの決定的処理
- ルールの役割：エージェントによる判断と行動の指示（ルールの記述自体はコードによる強制ではない）
- 対応エージェント：Claude Code・Codex・Pi（`cos start` の起動先はこの 3 種）。Hermes は会話入力元（`cos chat sync`）としてだけ扱い、起動エージェント・学習実行役には使わない

## ディレクトリ分離：`~/.cos/` と `~/COS/`

| 区分 | パス（環境変数・既定） | 用途・配置物 |
| --- | --- | --- |
| 内部設定・DB | `COS_HOME`（既定 `~/.cos/`） | `config.toml`・`memory.toml`・`cos.sqlite3`・`redact.key`・`lock`・`backups/`・`logs/`・`state/` |
| 人間向け作業場所 | `COS_WORKSPACE`（既定 `~/COS/`） | 全体用（`AGENTS.md`・`AGENTS.cos.md`）、`projects/<slug>/`、`tasks/`、任意の `local/` |

- `~/.cos/` にはプロジェクトフォルダ・`AGENTS.md`・`AGENTS.cos.md`・`tasks/`・`local/` を置かない。旧 `~/.cos-memory` と `AI_COMPANION_HOME` フォールバックは使用しない。
- `~/COS/projects/<slug>/` にはプロジェクト用 `AGENTS.md`、任意のプロジェクト固有 `AGENTS.cos.md`、`project.md`（プロジェクト登録・概要）、任意の利用者管理 `repos/` を置く。

## ルール境界と単一仕様配置

| 場所 | 区分 | 管理 | 役割 |
| --- | --- | --- | --- |
| `~/COS/AGENTS.md` | 製品ルール | `cos` が配置（編集不可） | 全体用の仕組み・安全境界・Memory 規則・読込順 |
| `~/COS/projects/<slug>/AGENTS.md` | 製品ルール | `cos` が配置（編集不可） | プロジェクト用の仕組み・安全境界・Memory 規則・読込順 |
| `~/COS/AGENTS.cos.md` | 個別ルール（共通） | 利用者が編集 | 確認粒度・返答形式・委任先・`repos/` 運用等の作業スタイル |
| `~/COS/projects/<slug>/AGENTS.cos.md` | 個別ルール（固有・任意） | 利用者が編集 | 特定プロジェクト向けの作業スタイル（共通より優先） |
| `<project_root>/AGENTS.cos.md` | 個別ルール（固有・任意） | 利用者が編集 | リポジトリ側に置く任意のプロジェクト用作業スタイル |
| `<project_root>/AGENTS.md`・`CLAUDE.md` | 対象ルール | 対象プロジェクト所有 | 対象の開発ルール（`cos` は作成・改変・上書きしない） |

- **単一仕様の配置**：`cos` / `cos start` は対象作業場所（`~/COS/` または `~/COS/projects/<slug>/`）に製品ルール `AGENTS.md` を配置する。置換/追記の二択（`--rules-choice`）・対話確認・`AGENTS.bak.md`・回復領域分岐は持たない。
- `~/COS/AGENTS.cos.md` は未存在時のみ雛形を置き、既存の個別ルールは絶対に上書きしない。プロジェクト固有の `AGENTS.cos.md` は利用者が任意に作成する。
- 個別ルールが安全境界（製品ルール）や対象プロジェクトのルールと両立しない場合は、実行を止めて利用者に確認する。

## 設定ファイル原本主義とプロジェクト登録

- **`~/.cos/config.toml`**：端末ごとの起動エージェント・モデル・effort・機能別 LLM・Memory 入口設定。削除済みの `host`（`[default]`・`[projects.<slug>]`）と `[orca]` テーブルは設定誤り（終了コード 2）で、消すべきキーを示す。
- **`~/.cos/memory.toml`**：タイムゾーン・取込ソース・許可プロジェクト（`[[projects]]`）・学習の日次上限（`daily_token_budget = 200000`）。
- **`~/COS/projects/<slug>/project.md`**：オーケストレーターが認識するプロジェクト登録・対象ルート（`- ルート: ~/...` または絶対パス）・概要。
- これらは利用者が原本例を参考に直接編集する（`cos setup`・`cos init`・`cos project` による生成や自動書き換えは行わない）。
- SQLite DB（`~/.cos/cos.sqlite3`）と秘密情報マスキング鍵（`~/.cos/redact.key`）は Memory コマンド初回実行時に自動初期化する。

## 8つのコア機能の動作

1. **`cos` / `cos start`**：
   - `--global`・`--project <slug>`・カレントディレクトリ（登録済み `project.md` のルート/worktree または `~/COS/projects/<slug>/` に一致すればそのプロジェクト、それ以外は全体用）でスコープを決定する。未登録フォルダの自動登録や未設定時の対話 setup は行わない。
   - ルールと記憶入口（hook・MCP）を配置し、最初の指示を作り、いまのターミナルでエージェント CLI（pi・codex・claude）を前面で起動する。起動先の選択・Orca の制御（タブ名付け・Orca タブ単位の二重起動判定・古いタブの付け替え）は持たない。Orca・herdr などではタブ・ペインを開いてその中で `cos start` を実行し、タブ名や二重起動の注意は個別ルール（`AGENTS.cos.md`）とスクリプトで扱う。
   - Antigravity は委任先専用。`--agent`・設定のどちらで指定しても、何も配置・起動・記録せず「antigravity は cos start 非対応（委任先専用）」と表示して終了コード 2 で止める（`--print` も同じ）。Hermes も同じく「hermes は cos start 非対応（対応: codex, claude, pi）」で終了コード 2（会話ログの取込は `cos chat sync` で維持）。
   - 範囲ごとの排他：エージェント検証の直後、ルール配置・Memory 設定配置・起動記録より前に `~/.cos/state/locks/global.lock` または `project-<slug>.lock` へ `flock` の排他ロック（非ブロッキング）を取り、エージェント CLI の終了と記録の確定まで保持する。取得できなければ保持中の pid・agent・開始時刻を示し、何も配置・記録せず終了コード 3（`cos_memory` のロック中と同じ）で止める。全体とプロジェクト、別のプロジェクト同士は並行して起動できる。ロックの fd は子プロセスへ継承させず（`O_CLOEXEC`）、異常終了時は OS が解放するため残骸のロックは起動を妨げない。`--print` はロックを取らない。
   - 起動の記録は `~/.cos/state/launches/` に残す（起動前に starting、終了コード 0 で started、0 以外は結果不明として再起動しない）。
   - `--print` は起動や配置を行わず起動指示の内容のみ表示する。
   - ロック取得後・配置の前に、同じ範囲の登録（下記）で見張りが止まったものを確認し、登録したエージェントが生存または生存を確認できなければ何も配置・記録せず終了コード 3。終了していれば（PID が別プロセスに再利用された場合を含む）その記録を `ended`（`guard_lost`）に直して起動する。
   - **再開セッションの後付け登録（`--attach` / `--release`、macOS のみ）**：`cos start` を経ずに再開したオーケストレーター（Orca の再開チャット、ターミナルで再開した Claude・Codex・Pi）を範囲の稼働中として登録する。
     - 対象指定：`--pid <pid>` と `--global` または `--project <slug>` の明示が必須（`cos start --attach --print` は読み取りだけで、祖先の対応エージェントまたは `--pid` の対象と、作業フォルダから決まる範囲を表示する）。対象は同じ uid の claude・codex・pi のプロセス（libproc の名前、node の場合は argv で判定）で、プロセスの作業フォルダが指定範囲の作業場所（`~/COS/` または `~/COS/projects/<slug>/`）と同一であること。リポジトリ・worktree・`repos/` など COS 作業場所以外は登録しない。別ユーザー・確認不能なプロセスは終了コード 2。
     - 手順：対象確認 → 範囲ロック取得（取れなければ終了コード 3）→ 見張りが止まった登録の確認（上記と同じ、生存・確認不能なら終了コード 3）→ ロック外セッションの注意表示（下記、対象とその子孫・祖先は除く）→ 起動記録 `mode=attach`・`attaching`（`agent_pid`・`agent_started_us`）→ 見張り（guard）を別セッション（`setsid`）で起動し、ロックの fd を引き継ぐ → guard が kqueue `NOTE_EXIT` を対象 PID に登録した後で開始時刻を再照合し（PID 再利用の防止）、ロック情報を guard の pid・開始時刻に書き換えて `armed` を返す → 親はシグナル（SIGINT・SIGTERM・SIGHUP 等）を保留して `commit` を返す → guard は記録を `attached` にして `watching` を返す → 親は `watching` を受け取ったときだけ fd を解除せずに閉じて終了コード 0。親は guard 側のパイプ端を spawn 直後に閉じるので、guard の終了は親に EOF・EPIPE として届く。親は確定までロック fd を開いたままにするため、その間は解除（`--release`）を含め他の誰も記録を書かない。guard は `watching` の前には `failed` しか書かず、`commit` が来ない（親の終了で EPIPE・EOF、または時間切れ）・SIGTERM を受けたなどの場合は `failed` にして終了する。親は `watching` が来なければ（EOF・EPIPE・10 秒）guard を止め、記録を `failed` にしてロックを解放し終了コード 1（対象が先に終了していれば 2）。`watching` 受信後に親が SIGKILL された場合は登録が成立しており、`cos status` で確認できる。
     - 終了：対象プロセスが終われば guard が記録を `ended` にしてロックを解放する。登録の寿命は OS プロセスの寿命で、Orca のセッション ID やチャットとは結び付けない。プロセスが作り直されたら（再開・Orca による再生成）登録は終わり、再登録が必要。対象が `exec` しても同じプロセスなので登録は続く（終了で解放）。
     - クラッシュ：guard が異常終了すると OS がロックを解放するため、記録（`attaching`/`attached`）の (pid, 開始時刻) で生存を確認し、生存または確認不能なら `cos start`・`--attach` を拒否する（フェイルクローズ）。記録はすべて一時ファイルからの原子的置換で、書き込み途中のクラッシュでも壊れた記録を残さない。`attaching` のまま止まった記録も同じく生存確認の対象になる。
     - 解除：`--release --global|--project <slug>` は、保持者が登録の guard なら、ロック情報の pid の uid と開始時刻が一致したときだけ SIGTERM を送り（最大 5 秒待つ）、記録を `released` にする。5 秒で終わらなければ「解除はまだ完了していない」（終了コード 1）、その間に別の起動・登録が範囲を取れば終了コード 3、保持者を確認できなければ 1、登録の確定前なら 3 と、実際の状態どおりに報告する。見張りが止まった登録はロックを取って `released` にする。保持者が `cos start` なら終了コード 2（そのエージェントを終了する）。エージェント自体は止めない。
     - 分離：登録・解除は Memory の設定・承認（`.mcp.json`・`.claude/`・`.codex/`・`.pi/`・`memory.toml`・DB）、ルール配置、最初の指示の注入に一切触れない。再開セッションの記憶入口は既存の project hook（resume）が担う。Orca へは問い合わせない。
     - ロック外セッションの注意表示（macOS）：同じ uid の claude・codex・pi のうち、作業フォルダが範囲の作業場所と同一で、ロック保持者（`cos start` とその子孫・登録の対象）や見張りが止まった登録の対象に当たらないプロセスを、プロセス一覧（libproc `proc_listallpids`）から読み取りだけで探し、同じプロセスの子は親にまとめて注意として表示する。`cos start`・`--attach` は止めず、`cos status` も表示だけ（拒否しない）。理由：同じフォルダで動かした作業エージェント（Worker）と別のオーケストレーターをプロセスから区別できず、拒否すると従来の `cos start` を塞ぎ、誤った pid の登録を勧めうるため。表示は特定の pid の登録を勧めず、そのセッションの中で `--attach --print` で確かめるよう案内する。作業フォルダを読めない自分のエージェントや一覧の取得失敗も黙って捨てずに表示する。argv（環境変数を含む KERN_PROCARGS2）は node のプロセスでだけ読み、保存・出力しない。
     - **保証の範囲（重要）**：登録も注意表示も、いま存在するプロセスだけが対象。Orca のチャットは依頼の合間にプロセスごと無くなり、次の依頼で同じ会話が新しいプロセス（`claude --resume=<id>`）として再開される（2026-12-06、同一チャットで 3 回の作り直しを実測）。このためアイドル中の Orca チャットは登録を維持できず、検出もできず、その間の `cos start` は成功する。再開後に二重になったオーケストレーターは注意表示でしか分からない。プロセスの寿命を越えて範囲を守る仕組みは本設計の外（要判断）。
     - 名前の判定は完全一致（`claude`・`codex`・`pi`、node の場合は argv、Claude のネイティブインストーラは実行ファイルのパス `…/claude/versions/<版>`）。`codex-code-mode-host` などの補助プロセスは対象にしない。
     - 操作導線：再開したセッションは古い製品ルールを読んだままで登録方法を知らないことがあるため、導線は製品ルールに頼らず `cos start`・`cos status` の注意表示と本書・セットアップ手順で示す。利用者がそのセッションに `cos start --attach --print` と登録を頼むか、別のターミナルから `--pid` で登録する。
     - 未対応 OS：macOS 以外では `--attach`・`--release` を終了コード 2 で拒否し、ロック外セッションの注意表示も行わない（通常の `cos start` は従来どおり）。
2. **`cos status`**：
   - `~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md`、全体用・プロジェクト用それぞれの前回の `cos start` の記録と、ロック保持中なら「稼働中（pid=… agent=…）」（登録なら「稼働中（登録 agent=… agent_pid=… guard=…）」）、見張りが止まった登録の対象が生存または確認不能なら「要確認」、launchd スケジュール、不足項目を読み取り専用で表示する。Orca には問い合わせない（Orca が無い環境でも同じく動く）。
3. **`cos chat sync | view | mcp`**：
   - `memory.toml` の許可プロジェクトに属するセッションログを同期し、二分木と秘匿化本文を `~/.cos/cos.sqlite3` に保存する。`view` で予算内表示、`mcp` で stdio MCP サーバー（`memory_view`・`memory_zoom`・`memory_date`・`memory_logs`・`memory_search`・`memory_origin`）を提供する。
4. **`cos learn`**：
   - 会話木の枝から学習し、プロジェクト知識を自動公開する（日次 200,000 トークン上限、legacy digest フォールバックなし）。
5. **`cos knowledge list | search | add | revoke`**：
   - 公開済み知識の一覧・検索・手動追加・オーナー指示による理由付き取り消しを提供する。
6. **`cos hook`**：
   - エージェントの会話入口および MCP 設定の最小フックを導入・確認・削除する。
7. **`cos schedule`**：
   - macOS launchd に日次ジョブ（`backup` → `chat sync` → `learn`）を登録・確認・解除する。
8. **`cos backup`**：
   - `~/.cos/cos.sqlite3` の安全なオンラインバックアップを `~/.cos/backups/` に作成する。

## 削除済み旧経路と未検証事項

- 本書および関連仕様書の単一仕様（8 コア機能・`~/.cos` と `~/COS` の分離・設定ファイル原本主義）に基づき、旧経路（`cos setup`・`cos init`・`cos restart`・`cos project`・`rule_placement` 二択分岐・起動先の選択（`--host`）と Orca 起動・`herdr`/`background` ホスト・旧 Task Workspace / `.aidd` 読取・`cos ct`・旧 v1 経路）は削除・統合済み。
- 現行配置での実エージェント（Claude Code・Codex・Pi）のルール読込順、実ログ取込、実環境での MCP/hook/launchd 動作は実機検証が必要であり、未検証事項を実装確認済みとして扱わない。
- 後付け登録（2026-12-06 確認）：Orca はチャットを次の依頼で起こすときに同じ会話を `claude --resume=<id>` の新しいプロセスとして作り直した（同一チャットで pid が変わったことを実測）。このため Orca チャットの登録は依頼の合間に終わりうる。プロセスの走査は再開プロセスを作業場所のロック外エージェントとして検出した（一時 COS_HOME で実測）。次の依頼までの間は旧プロセスが存在しない（以前の pid は消えていた）。Orca チャットの Claude はツールのシェルから祖先検出・登録でき、guard はツール呼び出しの終了後も残る。ターミナルの claude・codex・pi（pty で起動した実 CLI、一時 HOME）は別シェルからの `--pid` 指定で検出・登録でき、終了で `ended`・ロック解放になる。未検証：Codex・Pi のツールのシェル（サンドボックスを含む）から実行したときに guard が残るか（残らなければ見張り停止としてフェイルクローズになる）、Orca がチャットのプロセスを作り直す条件、スリープ・復帰後の kqueue 通知。
