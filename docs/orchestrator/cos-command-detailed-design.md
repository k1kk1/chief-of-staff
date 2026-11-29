# COS コマンド統合 詳細設計書

## 1. 対象と構成
実装は `bin/cos` と `pyproject.toml` の `cos` scriptを入口に、dispatcherが既存CLIの `main(argv)` を呼ぶ。現行 `src/cos_orchestrator/__main__.py` はsetup/start/delegate/collect/verifyへ振分け、`src/cos_memory/cli.py` はargparseで各Memory機能を公開する。`cos-memory` scriptは廃止し、新しい入口はroutingだけを担い機能ロジックを複製しない。

## 2. コマンド契約
| 入力 | 行先 | 条件 |
|---|---|---|
| `cos` / `cos start` | orchestrator start | start host resolverを適用 |
| `cos restart` | 同期→未照合一覧作成→start | 同期必須。失敗時は起動しない |
| `cos launch [-- args]` | Memory start | `--`以後の引数はcodexへ保持 |
| `cos delegate/collect/verify` | orchestrator既存main | 引数列を保持 |
| `cos ct ...` / `knowledge ...` / `learn` / `log ...` / `status` / 管理verb | Memory CLI | 対応する既存subparser契約に従う |
| `cos knowledge reject <ID>` | Memory CLI top-level `judge-reject <ID>` | 必須位置引数IDを転送し既存mainの終了コードをそのまま返す。旧 `python3 -m cos_memory judge-reject <ID>` は維持 |
| `cos setup` | orchestrator setup + Memory init | 既存物を保護し、順序/部分失敗の再開仕様を設計・テスト |

read-only `python3 -m cos_memory judge-reject --help` で確認した既存契約はトップレベルverb `judge-reject` と必須位置引数 `ID`。`cos knowledge reject <ID>` はこの既存CLIへ転送し、旧 `python3 -m cos_memory judge-reject <ID>` は変更しない。

## 3. Host/agent解決
1. `--host` > project host > `[start] host` または `[delegate] host` > `[default] host`。既定orca。
2. agentの既存解決: CLI > project agent > default agent。agent IDとhost IDは別名前空間。
3. model/effortは現OrchestratorのCLI > `[agents.<id>]` > host既定。effort単独指定の扱いは既存startに準拠。
4. 対応表: start=orca/herdr/here、delegate=orca/herdr/background。未対応verb/hostはlaunch前にエラー。
5. Agent CLI仕様をagent registryで管理し、host adapterはstart/read/nameを実装。実CLI引数はMockテストから固定せず、各CLI read-only help/公式資料による確認を完了条件とする。

## 4. Adapter契約
| 操作 | 入力 | 返却 | 副作用/再実行 |
|---|---|---|---|
| `start(agent, prompt, options)` | Host-neutral request | launch receipt（host, agent, session/handle, status） | 外部起動、非冪等。結果不明なら再実行禁止 |
| `read(receipt)` | launch receipt | text/file reference/status | read-only、冪等 |
| `name(receipt, label)` | receipt,label | status | host表示名変更、再呼出し可能性を個別確認 |

orcaの現行`start.py`は `orca agent launch`とタブrenameを直接実行する。これをorca adapterへ移す際、既存launch引数とrename失敗時の挙動をMock回帰する。herdrの `tab/pane/agent`操作、hereの端末直起動、backgroundのone-shotと出力ファイルは未検証で確定実装しない。

## 5. 設定と状態
- Config正本: `COS_HOME/config.toml`。追加するhost設定はdefault/start/delegate/projectの各テーブル。厳密schema検証、未知host拒否。
- 起動履歴正本: `COS_HOME/state/`。一回の起動を一記録とし、開始時刻、agent、host、command、結果、session/出力参照を保持。保存形式・排他・ローテーションは実装チケットで決め、部分書込を避ける。
- 未照合委任の正本はTask Workspace内verify記録がない状態。別途完了状態を複製せず、start prompt用一覧を都度読み出す。
- Knowledge DBはMemory既存設定・DBの管理に委譲。dispatcherは本番DBの初期化を暗黙実行しない。

## 6. 起動・再作成フロー
1. Parse後、verbと用途を決定。設定エラーは副作用前に停止。
2. stateから直近起動を1行表示（記録なしなら省略）。
3. 通常 start は同期せず、既存indexと未照合委任一覧をpromptへ追加する。restart は同期を必須とし、同期失敗時は起動しない。2026-11-28の実測は本番 `ct build` 3件・計11秒と dry-run の未要約202件。これは全件同期の代表値ではなく、全件同期時間・トークン消費は未検証のため、通常 start での同期は採用しない。
4. adapter.startを一度呼び、receiptを保存。起動成否不明時はreceipt/hostを調査するよう案内し、二重起動しない。
5. delegateは既存Task Workspace生成・launch経路へhost interfaceを挿入。host結果の返却後もcollectとverifyが済むまで完了扱いしない。

## 7. Error/exit契約
| 状況 | 終了/返却 | 回復 |
|---|---|---|
| 未知verb/host、用途不対応 | argparse相当の非0 | usage表示、外部作用なし |
| config不正/不足 | 非0 | パスと項目名を示し修正後再実行 |
| host起動失敗 | host終了値または非0 | 明確な失敗のみ利用者が再試行 |
| 起動結果不明 | 非0・unknown状態 | sessionを照合、再launch禁止 |
| return read失敗 | 未回収 | read再試行は可、agent再起動不可 |
| 起動記録失敗 | 明示的失敗/警告 | 成功扱いを避け、receiptを表示 |
| setup段階失敗 | 段階を特定し非0 | 既存内容を保護し安全な再開を可能にする |

## 8. 実装チケット分割（依存順・所有ファイル）
| 順 | チケット案 | 所有範囲 | 依存 | Mock検証 |
|---|---|---|---|---|
| 1 | dispatcher/legacy入口 | `src/cos_command/dispatcher.py`, `src/cos_command/__main__.py`, `pyproject.toml` | なし | argvと呼出先をMockし各verb引数/exit値を確認。旧module入口も回帰 |
| 2 | host config/resolver | `src/cos_command/config.py`, `tests/orchestrator/test_cos_config.py` | 1 | 一時configで優先順位、不正値、用途不可を表駆動 |
| 3 | adapter契約とorca移植 | `src/cos_command/hosts/*`, `src/cos_orchestrator/start.py`, 関連tests | 2 | subprocessをMockしlaunch argv、rename失敗、unknown結果で二重起動なし |
| 4 | herdr/here/backgroundとagent registry | `src/cos_command/hosts/*`, `src/cos_command/agents.py`, tests | 3 | subprocess/protocol全置換、引数・返却ファイル・失敗を検証。未確認CLIは接続禁止で契約のみ |
| 5 | start/restart state +未照合一覧 | `src/cos_command/start.py`, `src/cos_command/state.py`, tests | 2,3 | temp COS_HOME、clock・ct sync・workspaceをMock、記録表示・一覧・unknown抑止を検証 |
| 6 | Memory command aliases/launch/setup統合 | `src/cos_command/dispatcher.py`, setup adapter, tests | 1,2 | 既存mainをMock、setupの既存ファイル保持・部分失敗、`--`引数維持を確認 |
| 7 | packaging/bin shim + 統合回帰 | `bin/cos`, `pyproject.toml`, tests | 1-6 | PATH/PYTHONPATHを一時環境で検証。実host/DB/モデルなし |

各チケットは実装者が所有ファイルを分離する。特に順3〜5の `hosts/*` 共有編集は同時に行わず、順序を守る。実機host確認は独立承認後の別作業で、本設計のMockテストで代替して実行しない。

## 9. 検証計画
- 単体: dispatcher表、resolver優先順位、adapter入出力、state serialization、legacy entry。`cos knowledge reject TEST-ID` が `cos_memory` のトップレベル `judge-reject TEST-ID` に同一IDを渡すこと、既存handlerの返却終了コード（0成功、1処理エラー、2設定誤り、3ロック中、4予算超過）をそのまま返すことをMockで確認。旧 `python3 -m cos_memory judge-reject TEST-ID` も既存どおり利用できることを回帰確認。
- Mock E2E: `PATH`・`HOME`・`COS_HOME`・`COS_MEMORY_HOME`を一時dirへ向け、全host起動/read/nameをfake executable/APIで置換。
- 外部境界: assertで実host CLI未起動、HTTP未送信、モデル未呼出、本番DBパス未参照、hook/launchd未変更を検証。
- 計測: ct sync時間、モデル呼出有無、起動/read所要時間、件数と失敗数をfake clockまたはMockで記録。
- 実装前確認: herdr/Pi/Hermes/Claude引数・Orca worktree pathはread-only help/資料で根拠を得る。得られなければOpenのまま adapter実接続を保留。

## 10. 承認・副作用
本件設計/Mockではsetup実行・PATH書込・host接続・外部モデル呼出をしない。実利用者による `cos setup` のDB初期化・PATH配置、およびhost外部起動は明示確認が必要。従量課金は不可。既存hook/launchdは変更しない。

## 11. 現状確認済み事項
- `pyproject.toml` の公開scriptは `cos = cos_command.dispatcher:main` のみ。旧 `cos-memory` 実行scriptに実行時互換性はない。
- `cos_orchestrator.__main__`はsetup/start/delegate/collect/verifyだけをdispatch。
- Memory helpはinit/project/discover/ingest/run/triage/learn/skills/knowledge/ct/start/hook/backup/schedule/hint/status/judge-reject/replayを提示。
- `cos_orchestrator.start`はOrca直接起動、会話木indexを最大16000文字でpromptに含め、成功後tab renameを試す。
- `cos_orchestrator.config`はagent/model/effortを扱うがhost設定はない。
- Memory CLIの既存verbはトップレベル `judge-reject ID`（read-only helpで確認）。新入口 `cos knowledge reject ID` はこのトップレベルverbに転送し、Python module入口 `python3 -m cos_memory judge-reject ID` は維持する。

## 12. Assumptions / Open Questions
- ASSUMPTION: `cos_memory.cli.main(argv)`にargvを渡せる。異なる場合dispatcher adapterを既存契約に合わせて変更し、旧入口を維持する。

未決定。事実として扱うな。
- 2026-11-28時点の限定実測：実FM ct build 3件・計11秒、dry-run 未要約202件。全件同期時間・トークン消費は未検証で、この実測を全件同期の代表値とみなさない。追加の本番同期を行わず、通常 start は同期しない。restart の同期必須・失敗時起動抑止は維持する。
- `cos setup` PATH配置先、DB initの条件と複合操作の再開契約。
- herdr API/CLI、pi/hermes one-shot構文、SSH Claude引数、Orca worktree実体一致。
- stateファイル形式、複数同時run排他、保持期間。

## 13. Design Acceptance
- [ ] 7実装単位の依存が循環せず所有範囲が特定される（検証：チケット化時の依存グラフレビュー）
- [ ] 全host外部作用がMockで検証可能で、本番接続なしに回帰できる（検証：Mock E2E）
- [ ] 旧entrypoint・help記載verbとの互換差分が明示される（検証：単体/CLI help snapshot）
- [ ] `cos knowledge reject ID` がトップレベル `judge-reject ID` にIDを転送し、既存handlerの終了値をそのまま返す（検証：read-only help契約に沿うMockテストとPython module入口回帰）
- [ ] すべての未検証CLIを確定契約として扱っていない（検証：実装前read-only資料確認とレビュー）
