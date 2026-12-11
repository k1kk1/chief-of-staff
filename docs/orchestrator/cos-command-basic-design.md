# COS コマンドとオーケストレーター 基本設計

> **位置づけ**：`cos` コマンドとオーケストレーターの基本設計（10 コア機能・単一仕様・未検証事項は末尾に記す）

**`cos` を入口に 10 のコア機能で全体またはプロジェクトの作業場所を開き 作業依頼と会話の知識を利用する**

- 要件の正本：[製品要件](../requirements.md)・[COS コマンド要件](cos-command-requirements.md)
- 設定例と手順：[セットアップと利用](cos-orchestrator-setup.md)
- `cos project`・`cos task` の動作と JSON 契約：[`cos project`・`cos task` 基本設計](cos-project-task-design.md)

## 構成と責務

| 構成 | 責務 |
| --- | --- |
| `cos`・`src/cos_command/` | 10 コアコマンドの引数振り分け・起動・状態確認・Memory 呼び出し |
| `src/cos_orchestrator/` | スコープ解決・単一仕様のルール配置・起動文脈・状態の組み立て |
| `src/cos_command/project.py`・`src/cos_command/task.py` | プロジェクト作業場所の作成・タスク記録（`task.json`）・worktree・タスクのセッションの起動とロック・JSON 出力 |
| ホストの連携層（cos-herdr-app の `herdr-cos`） | Herdr App のスペース・タブ・ペインの作成と命名・ライブ状態の突き合わせ（`cos` の `--json` だけを使う。コアの外） |
| 製品ルール・個別ルール・スキル | 依頼の整理（4要素）・作業担当への受け渡し・返却の照合 |
| COS Memory (`src/cos_memory/`) | 会話の取込・秘匿化・二分木と view・MCP・学習と知識管理・hook/schedule/backup |
| 起動先 | `cos start`・`cos task start` を実行したターミナル（エージェント CLI を前面で実行） |

- コードの役割：設定読込・スコープ解決・単一仕様のルール配置・起動・DB 管理などの決定的処理
- ルールの役割：エージェントによる判断と行動の指示（ルールの記述自体はコードによる強制ではない）
- 対応エージェント：Claude Code・Codex・Pi・Antigravity（`cos start`・`cos task start` の起動先はこの 4 種）。Hermes は会話入力元（`cos chat sync`）としてだけ扱い、起動エージェント・学習実行役には使わない

## ディレクトリ分離：`~/.cos/` と `~/COS/`

| 区分 | パス（環境変数・既定） | 用途・配置物 |
| --- | --- | --- |
| 内部設定・DB | `COS_HOME`（既定 `~/.cos/`） | `config.toml`・`memory.toml`・`cos.sqlite3`・`redact.key`・`lock`・`backups/`・`logs/`・`state/` |
| 人間向け作業場所 | `COS_WORKSPACE`（既定 `~/COS/`） | 全体用（`AGENTS.md`＝個別ルール、`AGENTS.global.md`・`AGENTS.common.md`＝製品ルールへのリンク）、`projects/<slug>/` |

- `~/.cos/` にはプロジェクトフォルダ・個別ルール（`AGENTS.md`）・`tasks/` を置かない。置くのは製品ルールの原本だけとする。
- `~/COS/projects/<slug>/` には `AGENTS.md`（個別ルール）、`AGENTS.project.md`・`AGENTS.common.md`（製品ルールへのリンク）、`project.md`（プロジェクト登録・概要）、任意の利用者管理 `repos/`、タスク記録と worktree の `tasks/<task>/` を置く。全体用タスクは `~/COS/tasks/<task>/` に置く。

## ルール境界と単一仕様配置

| 場所 | 区分 | 管理 | 役割 |
| --- | --- | --- | --- |
| `~/COS/AGENTS.global.md` | 製品ルール（全体用） | 原本は `~/.cos`、`cos` がリンク配置（編集不可） | 共通ルール・個別ルール・登録プロジェクトのルールを読む順、全体用の Memory 読み込み |
| `~/COS/projects/<slug>/AGENTS.project.md` | 製品ルール（プロジェクト用） | 原本は `~/.cos`、`cos` がリンク配置（編集不可） | 共通ルール・個別ルール・`project.md`・`../../AGENTS.md`・登録ルートの `AGENTS.md` を読む順、プロジェクト用の Memory 読み込み |
| `~/COS/AGENTS.common.md`・`~/COS/projects/<slug>/AGENTS.common.md` | 製品ルール（全体用・プロジェクト用の共通） | 原本は `~/.cos`、`cos` がリンク配置（編集不可） | 起動後の待機・推測しない・前回起動が結果不明のときの確認・Memory の使い方・入口が未確定のときの案内・`cos` コマンドの参照先・しないこと（委任した実装を引き取らない、ワーカーへ直接指示しない、承認なしに片付けない、`task.json` を直接編集しない） |
| `~/COS/AGENTS.md` | 個別ルール（共通） | 利用者が作成・編集（雛形と参照行は `cos` が用意） | 進め方や作業スタイル |
| `~/COS/projects/<slug>/AGENTS.md` | 個別ルール（固有） | 利用者が作成・編集（雛形と参照行は `cos` が用意） | 特定プロジェクト向けの進め方や構成 |
| `<project_root>/AGENTS.md`・`CLAUDE.md` | 対象ルール | 対象プロジェクト所有 | 対象の開発ルール（`cos` は作成・改変・上書きしない） |

- **単一仕様の配置**：`cos` / `cos start` は製品ルールの原本を `~/.cos` にコピーし（差分があれば更新）、対象作業場所（`~/COS/` または `~/COS/projects/<slug>/`）へ同名でシンボリックリンクを張る。`AGENTS.common.md` は全体用・プロジェクト用の両方に張る。プロジェクト用の起動では全体用にも張る。正しいリンクなら何もせず、違うリンクは一時リンクからの `rename` で置き換え、リンク以外のものは `<名前>.bak`（既にあれば `.bak.2` 以降）に名前を変えて控えてから張り、控えた場所を標準エラーに表示する。作業場所が `COS_WORKSPACE/projects` 直下の実ディレクトリでない（シンボリックリンクなど）プロジェクトは、配置の前に止める。`--print` は何も張らない。
- 個別ルール `AGENTS.md` は各作業場所に置く利用者のルールで、無ければ `cos` が雛形を置き、製品ルールへの参照行（`./AGENTS.global.md` または `./AGENTS.project.md` を含む行）が無ければ見出しの次に追加する。エージェントが規定で読む `AGENTS.md` から、この参照行で製品ルールへ辿る。利用者の内容の上書き・削除・Git 管理は行わない。
- 個別ルールが安全境界（製品ルール）や対象プロジェクトのルールと両立しない場合は、実行を止めて利用者に確認する。
- 製品ルールは中立を保ち、特定のエージェントやツールの用途制限・禁止や特定ワークフローの強制を含めない。進め方の型（例：Goal・Context・Constraints・Done when、タブ名付け）は個別ルールで任意に選ぶ。

## 設定ファイル原本主義とプロジェクト登録

- **`~/.cos/config.toml`**：端末ごとの起動エージェント・モデル・effort・機能別 LLM・Memory 入口設定。
- **`~/.cos/memory.toml`**：タイムゾーン・取込ソース・許可プロジェクト（`[[projects]]`）・学習の日次上限（`[review] daily_token_budget`、既定 200000）と 1 回の入力の上限（`review_max_input_tokens`、既定 4000）。
- どちらも知らない表・項目は設定の誤り（終了コード 2）とし、何も変えない。
- **`~/COS/projects/<slug>/project.md`**：オーケストレーターが認識するプロジェクト登録・対象ルート（`- ルート: ~/...` または絶対パス）・概要。
- これらは利用者が原本例を参考に直接編集する。
- **`cos project new <slug>`**：作業場所・`repos/`・`tasks/` を作り、製品ルールのリンクと個別ルールの雛形を `cos start` と同じ規則で置き、`project.md` が無いときだけ `O_EXCL` で作る（`# <名前>` と `- ルート:`。`--clone` は `repos/<name>` へ clone してそこをルートにする）。既存の `project.md` は上書きせず、ルートが異なれば終了コード 4。`memory.toml` は `--memory` のときだけ `[[projects]]` を追記し（同じ `id` があれば何もしない・書く前に `~/.cos/backups/` へ控える）、`--memory` なしでは追記例を表示する。`config.toml` は書き換えない。
- SQLite DB（`~/.cos/cos.sqlite3`）と秘密情報マスキング鍵（`~/.cos/redact.key`）は Memory コマンド初回実行時に自動初期化する。

## 10 のコア機能の動作

1. **`cos` / `cos start`**：
   - `--global`・`--project <slug>`・カレントディレクトリ（登録済み `project.md` のルート/worktree または `~/COS/projects/<slug>/` に一致すればそのプロジェクト、それ以外は全体用）でスコープを決定する。未登録フォルダの自動登録や未設定時の対話 setup は行わない。
   - ルールと記憶入口（hook・MCP）を配置し、最初の指示を作り、いまのターミナルでエージェント CLI（pi・codex・claude・antigravity）を前面で起動する。起動先の選択とホストの制御は持たない。Orca などではタブ・ペインを開いてその中で `cos start` を実行し（Herdr App では連携層 `herdr-cos` がスペースの先頭タブで `cos start --project <slug>` を起動する）、タブ名や二重起動の注意が必要なら、利用者が任意で個別ルール（`AGENTS.md`）やスクリプトで扱う。
   - Antigravity は `agy [--model <m>] [--effort <e>] --prompt-interactive <最初の指示>` で起動する。記憶入口は作業場所の workspace plugin `.agents/plugins/cos-memory/`（`plugin.json`・`mcp_config.json` の `cos-memory` MCP・`hooks.json` の `SessionStart` で view、各ターン最初の `PreInvocation`（`invocationNum` 0）で delta）に置き、`~/.gemini/` の個人設定は変更しない。作業フォルダの信頼と MCP ツールの許可は Antigravity が初回に利用者へ確認する。Antigravity は作業フォルダから Git ルートまでの上位 `.agents/` も読むため、プロジェクト用の起動で上位に COS Memory plugin があれば範囲を保てないとして何も起動せず終了コード 1 で止める。`--continue` / `--resume` の再開では `SessionStart` が発火しないため view は注入されない。
   - Hermes は「hermes は cos start 非対応（対応: codex, claude, pi, antigravity）」で終了コード 2（会話ログの取込は `cos chat sync` で維持）。
   - 範囲ごとの排他：エージェント検証の直後、ルール配置・Memory 設定配置・起動記録より前に `~/.cos/state/locks/global.lock` または `project-<slug>.lock` へ `flock` の排他ロック（最大2秒待機）を取り、エージェント CLI の終了と記録の確定まで保持する。取得できなければロック使用中と表示し（pid 等は参考情報）、何も配置・記録せず終了コード 3（`cos_memory` のロック中と同じ）で止める。全体とプロジェクト、別のプロジェクト同士は並行して起動できる。ロックの fd は子プロセスへ継承させず（`O_CLOEXEC`）、異常終了時は OS が解放するため残骸のロックは起動を妨げない。`--print` はロックを取らない。
   - 最初の指示は、役割（依頼を整理してリードに委任し、成果を完了条件と照合して報告する）、全体用かプロジェクト用か、作業場所、担当範囲（全体用は登録済みプロジェクトの一覧、プロジェクト用は project ID・ルート・登録・worktree・管理チェックアウト）、確かめた Memory 入口（hook・MCP の状態と可視範囲）、前回起動の事実、`--prompt-file` の内容だけで作る。ルールファイルを読む指示や固定のルール本文は入れず、製品ルール側に置く。
   - 会話の本文・会話一覧（地図）は最初の指示に入れない。記憶は配置した hook の `additionalContext`（Antigravity は `systemMessage`、Pi は拡張）と `cos-memory` MCP からだけ渡し、hook が未承認・信頼未確認の起動（Codex の trust pending、`--print`、再開を含む）でも同期や代わりの読み込みはしない。未確認のときは入口が未確定であることと、承認の手順（Codex は作業フォルダの信頼・`/hooks`・MCP 承認）を標準エラーに示す。
   - hook の入口（`cos_memory.chat.entry --hook`）は `cos chat sync` などが失敗すると、エージェントを止めない終了コード 1 で終わり、標準エラーには例外の型だけを出す。既知の失敗（`memory.toml` が現行仕様で読めない、DB の版が違う）に限って固定の文言と確かめた版の数値を添え、子プロセスの出力（設定の項目や値、パスを含み得る）は写さない。
   - 起動の記録は `~/.cos/state/launches/` に残す（起動前に starting、終了コード 0 で started、0 以外は結果不明として再起動しない）。会話 ID も同じ記録に残す（取り方は `cos task` と同じ）。
   - `--resume` は同じ範囲の直前の会話を、直前と同じエージェントで続ける。会話 ID がない・会話が見つからないときは警告して新しい会話で起動し、`--agent` で別のエージェントにしたときも新しい会話にする。`--resume` がなければ常に新しい会話で起動する。
   - `--print` は起動や配置を行わず起動指示の内容のみ表示する。`--print --json` は同じ内容を `cos.launch-plan/1`（`argv`・`cwd`・追加の `env`・`prompt`・取得予定のロック・記録予定の内容）で出す。
2. **`cos status`**：
   - `~/.cos/config.toml`、`~/.cos/memory.toml`、`~/COS/projects/<slug>/project.md`、全体用・プロジェクト用それぞれの前回の `cos start` の記録と、ロック保持中なら通常起動時は「稼働中（pid=… agent=…、情報は参考）」、その他のロック保持中は「範囲ロック使用中（起動または登録操作）」、launchd スケジュール、不足項目を読み取り専用で表示する。Orca には問い合わせない（Orca が無い環境でも同じく動く）。
   - 不足項目には、全体用と各登録プロジェクトの製品ルールのうち原本へのリンクでないものと、`~/.cos` 側に原本が無いもの、その直し方を含める。
3. **`cos chat sync | view | mcp`**：
   - `memory.toml` の許可プロジェクトに属するセッションログを同期し、二分木と秘匿化本文を `~/.cos/cos.sqlite3` に保存する。`view` で予算内表示、`mcp` で stdio MCP サーバー（`memory_view`・`memory_zoom`・`memory_date`・`memory_logs`・`memory_search`・`memory_origin`）を提供する。
4. **`cos learn`**：
   - 会話木の枝から学習し、プロジェクト知識を自動公開する（日次 200,000 トークン上限）。
5. **`cos knowledge list | search | add | revoke`**：
   - 公開済み知識の一覧・検索・手動追加・オーナー指示による理由付き取り消しを提供する。
6. **`cos hook`**：
   - `claude`・`codex`・`pi` について、通常セッション（Orca Worker 等）の会話入口フックおよび `cos-memory` stdio MCP 設定の登録・状態確認・解除を行う（`--project-dir PATH` 省略時は個人設定へ配置：`claude` は `~/.claude/settings.json` と `~/.claude.json`、`codex` は `~/.codex/hooks.json` と `~/.codex/config.toml`、`pi` は `~/.pi/agent/settings.json` と `~/.pi/agent/mcp.json`。`--project-dir PATH` 指定時はそれぞれ `<PATH>/.claude/settings.local.json`＋`<PATH>/.mcp.json`、`<PATH>/.codex/{hooks.json,config.toml}`、`<PATH>/.pi/{settings.json,mcp.json}`）。個人設定へ書き込むのは利用者が明示的に `cos hook install | uninstall` を実行したときに限り、`cos start` からは変更しない。Antigravity は `cos hook` に未対応（`cos start` では `.agents/plugins/cos-memory/` を利用）。
   - scope と入口ポリシー：`cos hook install` は `scope_mcp --scope cwd` と `entry --entry-role worker --memory-scope cwd`（global 導入時は `--global-hook` 付与）を登録する。`--scope cwd` は起動時 `cwd` から `memory.toml` の `[[projects]]` を「正規化 path 最長一致 → git common-dir の一意一致」で解決し、未登録フォルダや複数候補の曖昧一致時は `access.mode = "full"` でも広げず空範囲（DB・ロックを開かず空結果 / 無出力）として fail-closed に振る舞う。`worker` 役割で既定の `delta = false` のときは `UserPromptSubmit` で不要な `cos chat sync` を実行せず無出力とする。
   - 重複抑止と前提：`--global-hook` 付き入口は、実行時 `cwd` に `cos start` が配置した作業場所設定が存在する場合は view / delta の二重注入を抑止する（Pi 拡張でも別パスの作業場所拡張が登録済みなら global 側を停止し、`mcp.json` は作業場所を優先する）。stdio MCP の `cwd` 解決はクライアント起動時 `cwd` がセッションの `cwd` と一致することを前提とし、Claude Code・Pi・Codex のセッション起動時はセッション `cwd` で起動される（Codex のセッション外プローブ等 `CODEX_HOME` で起動するケースは安全に空範囲となる）。`cos hook status` は hook と MCP の登録状態・scope・実行パス切れ（`uv tool` 再導入後など）を読み取り専用で報告し、`cos hook uninstall` は利用者の既存設定を保ったまま COS 管理分だけを削除する。
7. **`cos schedule`**：
   - macOS launchd に日次ジョブ（`backup` → `chat sync` → `learn`）を登録・確認・解除する。
8. **`cos backup`**：
   - `~/.cos/cos.sqlite3` の安全なオンラインバックアップを `~/.cos/backups/` に作成する。
9. **`cos project new | list | show`**：
   - `new` は上の「設定ファイル原本主義とプロジェクト登録」のとおり。`list`・`show` は読み取りのみで、登録内容・`project-<slug>.lock` によるオーケストレーターの稼働・`memory.toml` 登録の有無・タスク件数を返す。
10. **`cos task new | list | show | start | resume | update | done | clean`**：
   - `new`：`tasks/<task>/task.json`（`status: planned`）を作り、作業場所の `repos/` 直下のリポジトリから `git worktree add` で `tasks/<task>/worktrees/<repo>/`（ブランチ `task/<task>`）を作る。`repos/<repo>` の checkout は変えない。同じ引数の再実行は既存を返して未作成の worktree だけ作り、食い違えば終了コード 4。途中の失敗は作成済みを残して `state: failed` と記録する。
   - `start`・`resume`：作業フォルダへ移り、最初の指示（リードは `brief.md`、ワーカーは担当の依頼、次に書く報告のパスなど）を作り、エージェントを子プロセスとして前面で動かし、起動と終了を `task.json` の `sessions[]` に記録する。`--role lead` はタスクごとのロック `task-<slug>--<task>.lock`（`flock`・最大2秒待機・`O_CLOEXEC`）を記録の前に取り、取れなければ何も記録せず終了コード 3。ルールと記憶入口の配置は行わない（`cos start` の受け持ち）。`resume` は `done`・`cleaned` からも `active` に戻し、片付け後は同じ場所に worktree を作り直す。`resume --new` は会話を引き継がず、依頼・前の報告・進捗のメモを渡して新しい会話で始める。`--guide-file`（`cos start` は `--prompt-file`）で呼び出し元が手順などを最初の指示に足せる。
   - `update`・`done`：状態（`planned → active ⇄ waiting → done → cleaned`、任意の状態から `abandoned`）と進捗・報告の場所を記録する。報告はセッションごとに残し、タスクの `report` はリードの最新を指す。記録を閉じずに終わったセッションは、次の書き込みで中断と記録する。`done` はリードの稼働中なら終了コード 4（`--force` で記録だけ完了）。何も削除しない。
   - `clean`：既定は削除の計画だけを示し、`--yes` で worktree を削除してマージ済みのブランチだけを消す。完了していないタスク・未コミット変更・未マージのコミット・稼働中のセッション（リードとワーカー）があれば何も消さずに終了コード 4。squash・rebase で内容が取り込み済みなら未マージでも止めない。`--force` は未マージのコミットだけを無視し、未コミット変更と未マージのブランチは消さない。
   - すべて `--json`（`cos.project/1`・`cos.task/1`・`cos.task-list/1`・`cos.launch-plan/1`・`cos.clean-plan/1`・`cos.error/1`）を持つ。コアはホストに問い合わせず、ホストの識別子（`HC_TERMINAL_ID` など）は値のまま `host_env` に記録するだけで動作を変えない。
   - 動作・JSON 契約・`task.json`・終了コード・ロックの詳細は [`cos project`・`cos task` 基本設計](cos-project-task-design.md) を正とする。

## 未検証事項

- 現行配置での実エージェント（Claude Code・Codex・Pi）のルール読込順、実ログ取込、実環境での MCP/hook/launchd 動作は実機検証が必要。


## 会話の明示登録

既存の会話は `cos start --attach --source <名前空間> --session-id <会話ID> --global|--project <slug>` で明示登録し、同じ範囲・名前空間・ID を指定した `--release` で明示解除する。登録はプロセス終了を越えて保持され、同じ範囲の起動と登録を拒否する。`cos status` は明示解除の必要性と破損を表示する。ロックのもとで登録の形式・チェックサム・権限を検査し、破損は自動解除しない。会話 ID は利用者の宣言で本人認証ではなく、同一 OS ユーザーの意図的な偽装や記録の完全削除は防げない。登録・解除は macOS で利用でき、他 OS でも既存登録を無視して起動しない。登録は Memory 設定・承認・DB と独立する。Orca の会話 ID は `ORCA_AGENT_SESSION_ID` や Orca のセッション ID 表示で確認でき、同じ会話の2ターンで一致したが、再起動後の安定性は未検証。

`COS_HOME` は本人所有の非公開ディレクトリとする。その内側の `state/` は本人所有かつ他ユーザーが書き込めないことを検査する。新規作成時は `0700` とする。
