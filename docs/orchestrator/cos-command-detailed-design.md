# COS コマンド統合 詳細設計書

> **更新（2026-12-02）**：起動先（host）の選択と Orca・herdr・background の起動は廃止した。`cos start` は常にいまのターミナルでエージェント CLI を前面で起動する（§3〜§7）。以下の §2・§8〜§12 に残る `restart`・`delegate`・`setup` 等は当時の計画で、現行の 10 コア機能は [基本設計](cos-command-basic-design.md) を正とする。

## 1. 対象と構成
実装は `bin/cos` と `pyproject.toml` の `cos` scriptを入口に、dispatcherが既存CLIの `main(argv)` を呼ぶ。現行 `src/cos_orchestrator/__main__.py` はsetup/start/delegate/collect/verifyへ振分け、`src/cos_memory/cli.py` はargparseで各Memory機能を公開する。`cos-memory` scriptは廃止し、新しい入口はroutingだけを担い機能ロジックを複製しない。

## 2. コマンド契約
| 入力 | 行先 | 条件 |
|---|---|---|
| `cos` / `cos start` | orchestrator start | いまのターミナルでエージェント CLI を起動（起動先の選択なし） |
| `cos restart` | 同期→未照合一覧作成→start | 同期必須。失敗時は起動しない |
| `cos launch [-- args]` | Memory start | `--`以後の引数はcodexへ保持 |
| `cos delegate/collect/verify` | orchestrator既存main | 引数列を保持 |
| `cos ct ...` / `knowledge ...` / `learn` / `log ...` / `status` / 管理verb | Memory CLI | 対応する既存subparser契約に従う |
| `cos knowledge reject <ID>` | Memory CLI top-level `judge-reject <ID>` | 必須位置引数IDを転送し既存mainの終了コードをそのまま返す。旧 `python3 -m cos_memory judge-reject <ID>` は維持 |
| `cos setup` | orchestrator setup + Memory init | 既存物を保護し、順序/部分失敗の再開仕様を設計・テスト |

read-only `python3 -m cos_memory judge-reject --help` で確認した既存契約はトップレベルverb `judge-reject` と必須位置引数 `ID`。`cos knowledge reject <ID>` はこの既存CLIへ転送し、旧 `python3 -m cos_memory judge-reject <ID>` は変更しない。

## 3. Agent解決
1. agentの解決: CLI `--agent` > `[projects.<slug>] agent` > `[functions.orchestrator]` > `[functions.default]` > `[default] agent`。起動先（host）の解決は持たない。
2. model/effortは CLI > `[functions.orchestrator]` > `[agents.<id>]` > エージェント CLI の既定。
3. Agent CLI 仕様は agent registry（`src/cos_command/agents.py`）で管理する。対応は pi・codex・claude・antigravity（`agy --prompt-interactive`）。hermes は「hermes は cos start 非対応（対応: codex, claude, pi, antigravity）」で終了コード 2（会話ログの取込は Memory 側で維持）。registry に無い ID も同じく終了コード 2。

## 4. 起動契約
| 操作 | 入力 | 返却 | 副作用/再実行 |
|---|---|---|---|
| 範囲ロックの取得 | COS_HOME, scope（global / project）, slug, agent | `ScopeLock`（取得失敗は `ScopeLocked`） | `state/locks/{global,project-<slug>}.lock`（0600・ディレクトリ 0700）へ `flock(LOCK_EX\|LOCK_NB)` を最大2秒再試行。取得後に `schema_version`・pid・scope・project・agent・started_at の JSON を書く。fd は `O_CLOEXEC` で子プロセス非継承。失敗時は `cos start` が終了コード 3・無副作用 |
| 登録（`--attach`） | scope, source, session ID | 0/1/2/3 | ScopeLock 下で記録を検証し atomic replace と fsync で永続化。 |
| ロック外セッション（注意） | COS_WORKSPACE, scope, slug, 除外 pid・除外する祖先 | `Unaccounted(found, unchecked, error)` | `attach.running_agents()`（`procinfo.list_pids` + `inspect`、同じ uid の対応エージェントだけ。argv は node のときだけ読む）→ `attach.unaccounted()`：cwd が範囲の作業場所と同一、除外 pid とその子孫・対象の祖先を除き、木の最上位だけ。cwd を読めない自分のエージェントと一覧の失敗も返す。`cos start`・`cos status` は表示だけで止めない |
| 解除（`--release`） | scope, source, session ID | 0/1/2/3 | ScopeLock 下で登録 ID と一致した場合だけ明示解除。 |
| 稼働中の確認 | COS_HOME, scope, slug | 保持中のメタ情報 dict または None | `state.active_lock()`：ロックファイルを読み取り専用で開き `flock(LOCK_SH\|LOCK_NB)` を試す。取れれば即解除して None。ファイルを作らない（`cos status` が使う） |
| 製品ルールのリンク確認（全作業場所） | COS_HOME, COS_WORKSPACE | 張り直した場所・直前の状態・控え（`projects.Relinked` の一覧） | `projects.relink_all()`：`deploy_product_rules()` の後、全体用と `projects.registered()` の各作業場所で `rule_state()` が `ok` でない製品ルールを、一時リンクからの `os.replace` で原本への絶対パスのリンクにする。実ファイルは内容が原本と同じか（`copy`）異なるか（`edited`）にかかわらず同じ手順で置き換える：`O_NOFOLLOW` で開いた1つの記述子から stat と内容を読み、`<名前>.bak`（既存なら `.bak.N`）を `O_CREAT\|O_EXCL\|O_NOFOLLOW` で確保して書き、置き換え直前にファイルが控えと同じ（dev・inode・mode・サイズ・mtime・ctime と内容）であることを確かめてから `os.replace` し、控えが原本と同じ内容なら置き換え後に消す。`missing` は上書きしない `os.symlink` で作り、既存のリンク（`broken`・`elsewhere`）は同じリンク（inode とリンク先）のままであることを確かめてから置き換える。途中で状態が変わったら判定からやり直す（最大5回）。残る幅：最後の確認から `os.replace` までの間（同じプロセス内の数システムコール分）に保存された編集は、ロックなしでは検出できず失われ得る。対象は全体用と `inside_registry()`（`COS_WORKSPACE/projects` 直下の実ディレクトリ）の作業場所だけ。`prepare_workspace()` は範囲外の作業場所で `ValueError`。各ルールの `OSError`（権限など）は `Relinked.error` として返し走査を続け、`cos start` は注意を表示する。ファイルでもリンクでもないもの・読めないものは張り直さない。個別ルール `AGENTS.md` には触れない。再実行は無変更。`--print` では呼ばない |
| 製品ルールの点検（読み取り専用） | COS_HOME, COS_WORKSPACE | `(問題, 直し方)` の一覧 | `projects.rule_problems()`：`$COS_HOME` の原本が実ファイルでない場合と、各作業場所の `rule_state()` が `missing`・`copy`・`edited`・`broken`・`elsewhere`・`other`・`unreadable` の場合と、`outside_places()`（シンボリックリンク等の作業場所）・`unreadable_places()`（権限で `project.md` を読めない作業場所）を返す（`cos status` の「足りないもの」） |
| エージェント CLI の前面実行 | agent, model, effort, prompt, 作業フォルダ | CLI の終了コード | 非冪等。0 以外は結果不明として再起動しない。範囲ロックは配置前から記録確定まで保持 |

Orca・herdr などの端末アプリの中で使うときは、利用者がタブ・ペインを開いてその中で `cos start` を実行する。タブ名の付与や二重起動の注意が必要なら、利用者が任意で作業場所の個別ルール（`~/COS/AGENTS.md` 等）やスクリプトで扱い、`cos` は端末アプリを制御しない（2026-12-02 確認：Orca のターミナルタブで直接起動した `claude` は `orca agent list` にターミナルエージェントとして表示される）。

## 5. 設定と状態
- Config正本: `COS_HOME/config.toml`。厳密schema検証。削除済みの `host`（`[default]`・`[projects.<slug>]`）と `[orca]` テーブルは消すべきキーを示す設定誤り（終了コード 2）とし、読み替えない。
- 起動履歴正本: `COS_HOME/state/`。一回の起動を一記録とし、開始時刻、agent、command（最初の指示は含めない）、scope/project、会話 ID、結果を保持。記録ごとに別ファイルで部分書込を避ける。
- 未照合委任の正本はTask Workspace内verify記録がない状態。別途完了状態を複製せず、start prompt用一覧を都度読み出す。
- Knowledge DBはMemory既存設定・DBの管理に委譲。dispatcherは本番DBの初期化を暗黙実行しない。

## 6. 起動・再作成フロー
1. Parse後、verbと用途を決定。設定エラーは副作用前に停止。
2. stateから直近起動を1行表示（記録なしなら省略）。
3. 通常 start は同期せず、既存indexと未照合委任一覧をpromptへ追加する。restart は同期を必須とし、同期失敗時は起動しない。2026-11-28の実測は本番 `ct build` 3件・計11秒と dry-run の未要約202件。これは全件同期の代表値ではなく、全件同期時間・トークン消費は未検証のため、通常 start での同期は採用しない。
4. 起動前に starting を記録し、エージェント CLI を一度だけ前面で実行する。終了コード 0 で started、0 以外は結果不明（unknown）、起動できなければ failed（終了コード 2）。結果不明でも自動では再起動しない。

## 7. Error/exit契約
| 状況 | 終了/返却 | 回復 |
|---|---|---|
| 未知verb・廃止オプション（`--host`・`--worktree`・`--new`） | argparse相当の終了コード 2 | usage表示、外部作用なし |
| `cos start` 非対応 agent（hermes など） | 終了コード 2 | 配置・起動・記録なし。対応 agent を指定 |
| config不正/不足・削除済みキー | 終了コード 2 | パスと項目名（消すべきキー）を示し修正後再実行 |
| エージェント CLI を起動できない | 終了コード 2・failed | 明確な失敗のみ利用者が再試行 |
| エージェント CLI が 0 以外で終了 | 終了コード 1・unknown状態 | セッションを確認、自動で再起動しない |
| return read失敗 | 未回収 | read再試行は可、agent再起動不可 |
| 起動記録失敗 | 明示的失敗/警告 | 成功扱いを避け、receiptを表示 |
| setup段階失敗 | 段階を特定し非0 | 既存内容を保護し安全な再開を可能にする |

## 8. 実装チケット分割（依存順・所有ファイル）
| 順 | チケット案 | 所有範囲 | 依存 | Mock検証 |
|---|---|---|---|---|
| 1 | dispatcher/legacy入口 | `src/cos_command/dispatcher.py`, `src/cos_command/__main__.py`, `pyproject.toml` | なし | argvと呼出先をMockし各verb引数/exit値を確認。旧module入口も回帰 |
| 2 | config検証 | `src/cos_orchestrator/config.py`, `tests/orchestrator/test_cos_config.py` | 1 | 一時configで優先順位、不正値、削除済みキーを表駆動 |
| 3 | （廃止）起動先 adapter・Orca 起動 | — | — | 2026-12-02 に削除 |
| 4 | agent registry | `src/cos_command/agents.py`, tests | 2 | 各 agent の argv、先頭 `-` の指示、非対応 agent を検証 |
| 5 | start/restart state +未照合一覧 | `src/cos_command/start.py`, `src/cos_command/state.py`, tests | 2,3 | temp COS_HOME、clock・ct sync・workspaceをMock、記録表示・一覧・unknown抑止を検証 |
| 6 | Memory command aliases/launch/setup統合 | `src/cos_command/dispatcher.py`, setup adapter, tests | 1,2 | 既存mainをMock、setupの既存ファイル保持・部分失敗、`--`引数維持を確認 |
| 7 | packaging/bin shim + 統合回帰 | `bin/cos`, `pyproject.toml`, tests | 1-6 | PATH/PYTHONPATHを一時環境で検証。実host/DB/モデルなし |

各チケットは実装者が所有ファイルを分離する。同じファイルの同時編集はしない。

## 9. 検証計画
- 単体: dispatcher表、resolver優先順位、adapter入出力、state serialization、legacy entry。`cos knowledge reject TEST-ID` が `cos_memory` のトップレベル `judge-reject TEST-ID` に同一IDを渡すこと、既存handlerの返却終了コード（0成功、1処理エラー、2設定誤り、3ロック中、4予算超過）をそのまま返すことをMockで確認。旧 `python3 -m cos_memory judge-reject TEST-ID` も既存どおり利用できることを回帰確認。
- Mock E2E: `PATH`・`HOME`・`COS_HOME`・`COS_MEMORY_HOME`を一時dirへ向け、エージェント CLI の実行を fake の run で置換。
- 外部境界: assertで実エージェント CLI 未起動、HTTP未送信、モデル未呼出、本番DBパス未参照、hook/launchd未変更を検証。
- 計測: ct sync時間、モデル呼出有無、起動/read所要時間、件数と失敗数をfake clockまたはMockで記録。
- 実装前確認: Pi/Claude/Codex の引数は read-only help/資料で根拠を得る。

## 10. 承認・副作用
本件設計/Mockではsetup実行・PATH書込・外部モデル呼出をしない。従量課金は不可。既存hook/launchdは変更しない。

## 11. 現状確認済み事項
- `pyproject.toml` の公開scriptは `cos = cos_command.dispatcher:main` のみ。旧 `cos-memory` 実行scriptに実行時互換性はない。
- `cos_orchestrator.__main__`はsetup/start/delegate/collect/verifyだけをdispatch。
- Memory helpはinit/project/discover/ingest/run/triage/learn/skills/knowledge/ct/start/hook/backup/schedule/hint/status/judge-reject/replayを提示。
- `cos start` は Orca を呼ばず、いまのターミナルでエージェント CLI を前面で実行する（2026-12-02）。
- `cos_orchestrator.config` は agent/model/effort を扱い、host 設定・`[orca]` は持たない。
- Memory CLIの既存verbはトップレベル `judge-reject ID`（read-only helpで確認）。新入口 `cos knowledge reject ID` はこのトップレベルverbに転送し、Python module入口 `python3 -m cos_memory judge-reject ID` は維持する。
- **`cos hook` 拡張と `--scope cwd`（2026-12-06）**：
  - `cos_memory.chat.scope_mcp --scope cwd` は実行時 `cwd`（または `--cwd`）から `memory.toml` の `[[projects]]` を `ingest._project_for_cwd`（path 最長一致 → git common-dir 一意一致）で解決し、未一致・曖昧一致・`memory.toml` 不在時は `access.mode = "full"` でも広げず、DB を開かず `WriterLock` も取らずに `MemoryMCP(..., scope="empty")` で空範囲として応答する（fail-closed）。
  - `cos_memory.chat.entry` は `--memory-scope cwd` と `--global-hook` を受け取り、`--global-hook` 時は `cwd` に `cos start` 由来の作業場所設定（`.claude/settings.local.json` / `.mcp.json` / `.codex/hooks.json` / `.codex/config.toml` / `.pi/settings.json` / `.pi/mcp.json` 等。ただし `$HOME` の個人設定自身を除く）があれば `cos chat sync` や `PreCompact` 文面を含め無出力で抑止する。また `worker` 等の `delta = false` ポリシーでは `UserPromptSubmit` 時に `cos chat sync` をスキップする。
  - `cos hook install | status | uninstall` は `claude`（`~/.claude/settings.json` + `~/.claude.json`、project 時は `.claude/settings.local.json` + `.mcp.json`）・`codex`（`.codex/hooks.json` + `.codex/config.toml`）・`pi`（`~/.pi/agent/settings.json` + `~/.pi/agent/mcp.json`、project 時は `.pi/settings.json` + `.pi/mcp.json`）で hook と MCP の双方を事前検証のうえ原子的・可逆的に管理する。`cos hook status` は hook / MCP / scope / 実行パス切れを報告する。Antigravity は現在 `cos hook` 未実装（禁止ではない）。
  - stdio MCP 起動時 `cwd` 検証（2026-12-06 実機コマンド確認）：隔離 `HOME` 上で `claude mcp get`・`pi mcp list`・`codex exec` が呼び出し元 `cwd` で stdio MCP を起動することを確認済み。一方 `codex app-server` の `mcpServerStatus/list` は `CODEX_HOME` で起動するため `--scope cwd` では安全に空範囲として動作する。

## 12. Assumptions / Open Questions
- ASSUMPTION: `cos_memory.cli.main(argv)`にargvを渡せる。異なる場合dispatcher adapterを既存契約に合わせて変更し、旧入口を維持する。

未決定。事実として扱うな。
- 2026-11-28時点の限定実測：実FM ct build 3件・計11秒、dry-run 未要約202件。全件同期時間・トークン消費は未検証で、この実測を全件同期の代表値とみなさない。追加の本番同期を行わず、通常 start は同期しない。restart の同期必須・失敗時起動抑止は維持する。
- `cos setup` PATH配置先、DB initの条件と複合操作の再開契約。
- pi one-shot構文、SSH Claude引数。
- stateファイルの保持期間（同じ範囲の同時起動は範囲ロックで排他済み）。

## 13. Design Acceptance
- [ ] 7実装単位の依存が循環せず所有範囲が特定される（検証：チケット化時の依存グラフレビュー）
- [ ] エージェント CLI の起動がMockで検証可能で、本番接続なしに回帰できる（検証：Mock E2E）
- [ ] 旧entrypoint・help記載verbとの互換差分が明示される（検証：単体/CLI help snapshot）
- [ ] `cos knowledge reject ID` がトップレベル `judge-reject ID` にIDを転送し、既存handlerの終了値をそのまま返す（検証：read-only help契約に沿うMockテストとPython module入口回帰）
- [ ] すべての未検証CLIを確定契約として扱っていない（検証：実装前read-only資料確認とレビュー）
