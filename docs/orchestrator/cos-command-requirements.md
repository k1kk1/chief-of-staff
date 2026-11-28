# COS コマンド統合 要件定義書

## 1. Goal
`cos` だけを共通入口として、既存のCOS Memory機能とオーケストレーター操作を利用できる。
起動先ホストを選び、既存利用者の旧入口も継続利用できる。

## 2. Problem
現状は `cos_memory` と `cos_orchestrator` が別入口で、利用者が機能の所在と起動方法を選び分ける必要がある。既存のhook・launchd・文書が旧入口を参照するため、一括置換は既存運用を壊す。

## 3. Non-Goals
- Orca のタブ名変更や古いタブの扱いの再設計
- 既存hook・launchdの再登録、既存自動化の移行
- 未承認の外部操作、従量課金のモデル呼び出し
- 不採用：旧入口を即時削除する。再導入禁止

## 4. Constraints
- Python 3.11以上、標準ライブラリ中心。現行 `src/cos_memory`・`src/cos_orchestrator` を維持する。
- `python3 -m cos_memory` と `python3 -m cos_orchestrator` は当面そのまま動作させる。
- 新しいhook/launchd登録では `cos` を記載するが、本件実装中に登録・変更しない。
- 本番DB変更・本番モデル呼出・外部サービス操作は禁止。未知のCLIはhelp/資料確認とMock検証に限定する。
- 強制層：権限・承認・テストの実装による強制が必要。文書だけで必須操作を担保しない。

## 5. Scope
| 対象 | In / Out |
|---|---|
| `cos`入口、start/restart/launchと既存コマンドへの振分け | In |
| host選択（orca/herdr/here/background）と設定優先順位 | In |
| 旧Pythonモジュール入口の互換 | In |
| Orcaタブ運用・フック/launchd再登録 | Out |
| 実ホスト接続の定性的品質評価 | Out |

## 6. Functional Requirements
- WHEN `cos` を引数なしで実行 THE SYSTEM SHALL `cos start` と同じ起動要求を扱う。
- WHEN `cos <既存コマンド>` を実行 THE SYSTEM SHALL 対応する既存mainへ引数を保って委譲する。
- WHEN `cos knowledge reject <ID>` を実行 THE SYSTEM SHALL `cos_memory` のトップレベル `judge-reject <ID>` に委譲し、旧 `python3 -m cos_memory judge-reject <ID>` を引き続き利用可能にする。
- WHEN `cos restart` を実行 THE SYSTEM SHALL 会話木更新後に未照合委任一覧を含めて新セッションを起動する。
- WHEN 起動要求がある THE SYSTEM SHALL コマンド指定 > プロジェクト設定 > 用途別既定 > 全体既定の順でhostを決定する。
- WHEN startまたはdelegateを実行 THE SYSTEM SHALL 対応host adapter経由で起動する。
- WHEN旧Python入口を呼び出す THE SYSTEM SHALL 現行動作を維持する。
- WHEN setupを実行 THE SYSTEM SHALL config・PATH配置・DB初期化を行い、既存物を無断上書きしない。

## 7. Business Logic
| 判断対象 | 優先順位/結果 |
|---|---|
| host | CLI > project > `[start]`/`[delegate]` > `[default]`; 既定orca |
| `start` host | orca / herdr / here は可、background不可 |
| `delegate` host | orca / herdr / background は可、here不可 |
| 前回起動記録 | 起動ごとに時刻・agent・hostを記録し、次回起動で前回分を1行表示 |
| 会話木更新 | 毎回更新案は未決。所要時間・モデル呼出を測り、重い場合restart時のみへ変更 |

## 8. I/O・Data・API
- CLI入口: `cos [command] [args...]`; `cos start [--agent --model --effort --host]`; `cos restart`; `cos launch [-- <codex args>]`。
- `cos knowledge reject <ID>` は `python3 -m cos_memory judge-reject <ID>` 相当のalias。必須位置引数 `ID` を同じ形で転送し、既存mainの終了コードをそのまま返す。旧Python module入口は変更しない。
- Host IDs: `orca`, `herdr`, `here`, `background`; agent IDs: `pi`, `claude`, `codex`, `hermes`。
- 設定: `[default] host`; `[start] host`; `[delegate] host`; project単位設定。設定ファイル・保存形式の細部は詳細設計で確定。
- 実例: `cos start --host here`。

## 9. Edge Cases / Error Handling
| 条件 | 振る舞い |
|---|---|
| host不正または用途非対応 | 副作用を起こさず引数エラー |
| 起動結果が不明 | 自動再起動せず、既存セッション/記録確認を案内 |
| 設定欠落/不正 | 決定不能を明示し停止。暗黙のhost代替をしない |
| 前回記録なし | 表示を省略し新規起動 |
| hostの返却取得失敗 | 失敗を記録し、done扱いしない |

## 10. Assumptions
- ASSUMPTION: 既存の各CLI mainを振分け層から呼べる。呼べなければ互換shim設計を止めて確認する。
- ASSUMPTION: 本番以外の一時領域でMock E2Eが可能。できなければ実ホスト実行せず受け入れを保留する。

## 11. Supplementary Information
ホストはエージェント選択とは独立する。orca/herdrはタブ起動とagent read、hereは現在端末で直接起動し返却読取なし、backgroundは端末なしで一回実行し出力ファイルを読む。実行CLIの引数は未検証のものを確定事実にしない。

## 12. Open Questions
未決定。事実として扱うな。
- `cos ct sync` の時間・モデル呼出有無を踏まえ、起動毎に同期するかrestart時だけにするか。
- herdrのタブ生成・エージェントprompt/read契約。
- pi/hermesの一回実行引数、Claude SSH remote-control引数。
- Orcaの `path:~/.cos` と登録済み実体パスの同一性。
- 初回setupでPATH配置する正確な場所・安全な既存物扱い。

## 13. Acceptance Criteria
- [ ] 全コマンドが単一入口から正しい既存mainへ振り分けられる（検証：引数を記録するMock）
- [ ] host優先順位と用途別可否が一致する（検証：表駆動単体テスト）
- [ ] 旧Python入口が維持される（検証：旧入口のMock回帰テスト）
- [ ] `cos knowledge reject <ID>` がトップレベル `judge-reject <ID>` にIDを転送し、既存 `python3 -m cos_memory judge-reject <ID>` の終了コードを返す（検証：既存CLI契約・aliasのMock比較）
- [ ] 承認なしに既存hook/launchd・本番DB・モデル・外部サービスを操作しない（検証：Mock E2Eと副作用監査）
- Goal: `cos`共通入口とホスト選択。主要制約: 旧入口互換。Non-Goal: 旧入口削除・既存自動化再登録。
