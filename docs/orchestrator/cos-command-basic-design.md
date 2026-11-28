# COS コマンド統合 基本設計書

## 1. Design Goal
単一の `cos` 入口からMemoryとOrchestratorの機能を選択し、設定されたホストで起動・委任する。従来のPython module入口は互換維持する。

## 2. Design Principles / 分離線
| 処理 | 決定的（コード） / 判断（LLM） | 理由 |
|---|---|---|
| CLI解析・コマンド振分け・host選択 | 決定的 | 再現可能な契約とエラーを保証 |
| top-level `judge-reject` alias解決 | 決定的 | 既存Memory CLI契約の互換を保つ |
| agent CLI引数構築・host操作 | 決定的 | 副作用の境界をMockできる |
| 委任内容・作業判断 | 判断（agent） | Orchestratorの役割を維持 |

## 3. System Configuration
| コンポーネント | 責務 | 依存先 |
|---|---|---|
| `bin/cos` / package entry | repo実体特定・環境設定・起動 | Python package |
| dispatcher | top-level verbから既存mainへ振分け | Memory/Orchestrator CLI |
| config resolver | host/agent/model/effort解決 | config file |
| agent spec | agent別CLI引数構築 | host adapter |
| host adapters | start/read/nameの共通境界とhost固有実装 | Orca/herdr/OS process |
| state recorder | 起動履歴の単一正本 | `COS_HOME/state` |

## 4. State & Data Design
| 状態 | 正本 | 保存先 | ID | ライフサイクル | 差分更新 |
|---|---|---|---|---|---|
| 設定 | config.toml | `COS_HOME/config.toml` | project/agent/host | setup生成、利用者編集 | 既存を保持し不足のみ作成 |
| 起動履歴 | 追記可能なrun record | `COS_HOME/state/` | run timestamp/unique id | 各startで追加、次startで前回表示 | 原子的作成を推奨、形式未確定 |
| 委任状態 | Task Workspace verify記録 | Task Workspace | task/session | verify記録まで未照合 | 既存workspace契約を維持 |
| 会話木 | Memory側の現行正本 | `COS_MEMORY_HOME` | 現行ID体系 | ct sync管理 | 現行同期処理に委譲 |

## 5. Context Design
| 層 | 中身 | 量の予算 | 更新と剪定 | 書き換えてよい主体 |
|---|---|---|---|---|
| 起動prompt | 会話木入口、未照合委任、起動文脈 | 会話木本文上限は現行startの16000文字を暫定参照、変更は要測定 | restart生成時に再構築 | dispatcher/Orchestrator |
| CLI設定 | host/agent/model/effort | 小規模TOML、上限未定 | setupは既存を上書きしない | 利用者/setup |
| Task Workspace | delegate依頼・返却・verify | 既存契約 | 既存手順 | orchestrator/担当 |

## 6. Tool & Interface Design
| ツール | 入力 | 出力 | 副作用 | 冪等性 | エラー |
|---|---|---|---|---|---|
| dispatcher | argv | mainの終了値 | 対象commandの副作用 | 振分け自体は有 | 未知verbはusage/非0。`cos knowledge reject <ID>` はMemoryのトップレベル `judge-reject <ID>` へIDを渡し、終了値をそのまま返す |
| config resolve | CLI/project/config | host/agent options | なし | 有 | invalid/missingは停止 |
| adapter.start | host・agent・prompt | launch receipt/session ID | 子プロセス/外部セッション | 無し。二重起動許容 | hostエラーを返す |
| adapter.read | host・session |返却内容 | 読み取り | 有 | unavailable/unknown |
| adapter.name | session・name |結果 | タブ名変更 | 同名なら実質有 | hostエラー |
| record run | run metadata | record ID | state追加 | run ID単位で有 | 書込失敗時は起動継続可否を明示 |

## 7. Flow & State Transition
1. `cos` はstart扱い、`cos <verb>` は明示verbをparse。
2. 設定を読みhostとagentを解決し、用途非対応なら副作用前に終了。
3. 起動前に前回recordを1行表示。restartは会話木を更新し未照合委任一覧を作る。
4. adapterで起動し、結果をrecordへ保存。起動結果不明なら再起動しない。
5. 起動後状態: `requested → launched → returned/read → verified`; 失敗はfailed、verify欠落はunverified。

## 8. Error & Recovery Design
| 失敗の分類 | リトライ / 再キュー | チェックポイント | 人間へ上げる条件 |
|---|---|---|---|
| parse/config | 自動再試行なし | なし | 設定修正が必要 |
| host起動明確失敗 | 起動再試行は利用者判断 | requested | host/agent修復後 |
| 起動結果不明 | 再起動禁止 | request記録とsession探索 | セッション確認が必要 |
| read/collect失敗 | 再キュー可、二重起動なし | launched/返却ファイル | 回収不能・不明結果 |
| state記録失敗 | 安全に記録できるまで成功扱い禁止 | launch receipt | 状態復旧が必要 |

## 9. Evaluation Design
- 評価ケース：各verbのrouting、`cos knowledge reject <ID>` と `python3 -m cos_memory judge-reject <ID>` のID転送・終了値同値性、host全種類、禁止組合せ、host失敗、前回記録なし/あり、unverified一覧、旧入口。
- 指標：起動件数、失敗件数、ct sync所要時間、モデル呼出有無。費用はサブスクリプション内のみ。
- 失敗分類：parse/config、host launch/read/name、state persistence、legacy routing。
- 回帰手順：単体のadapter/dispatcher Mock、次に一時COS_HOMEで自動E2E。実機CLIは承認・確認後のみ。

## 10. Enforcement & Approval Design
| 対象 | 仕組み（権限 / sandbox / hooks） | 承認者 | 承認が無い場合の既定の動作 |
|---|---|---|---|
| 外部host起動・通信 | adapter境界とMock、実CLIをテストから隔離 | オーナー | 実接続しない |
| モデル・従量課金 | provider/CLI選択と予算制限 | オーナー | 従量課金不可、呼出なし |
| hook/launchd変更 | 本件コードから登録処理を呼ばない | オーナー | 既存登録を変更しない |
| DB初期化/変更 | temp DBテスト、本番パス禁止 | オーナー | 本番DBに触らない |
| setup/PATH配置 | 既存パス検査、衝突時停止 | オーナー | 上書きしない |

## 11. Observability & Cost Design
- ログとイベント：run id、時刻、command、agent、host、結果、session/返却参照、duration、ct syncの所要時間と呼出有無。
- 予算：従量課金は禁止。モデル利用は承認済みサブスクリプション内。起動履歴の保存量上限は未決。
- 異常の検知：終了コード、adapter error、state記録失敗、未照合委任数を表示。

## 12. Assumptions / Open Questions
- ASSUMPTION: 既存CLI entryをimportして呼べる。不可なら互換shimを作る前に実装者が既存main契約を再確認する。

未決定。事実として扱うな。
- 起動毎のct syncとrestart限定のどちらを採用するか（計測待ち）。
- herdr / here / background の実CLI契約、host共通adapterの返却形式。
- state recordのファイル形式・ローテーション・同時起動時の排他。
- setupによるPATH配置場所・既存リンク/ファイルの衝突方針の細部。

## 13. Design Acceptance
- [ ] 単一正本と各host境界をコード配置・テストで確認（検証：構造レビュー）
- [ ] 全副作用がadapter経由でMock可能（検証：テストでsubprocess/host呼出を置換）
- [ ] 失敗・承認境界・未照合状態を評価ケースで確認（検証：Mock E2E）
