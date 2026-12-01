# COS オーケストレーターからの作業別委任

**COS オーケストレーターが依頼の主目的に合うスタイルと設定済みエージェントを選び brief を渡して委任**

`config/orchestrator/delegation.md` はこのリポジトリでの委任・返却条件 `config/orchestrator/styles/` は作業選択と受け手への指示の正本
汎用 brief の正本は `~/src/agent-skills/work-brief`。既存の `.pi/skills/` やローカルPiスキルは互換用の非正本であり 新規導入・原本管理の対象にしない。初期設定・利用方法は `docs/orchestrator/cos-orchestrator-setup.md` を参照

## 依頼から返却までの導線

```mermaid
flowchart TB
    OwnerIn["オーナー<br/>目的・条件を相談"] --> Orchestrator["COS オーケストレーター<br/>分類・brief"]
    Orchestrator --> Ready{"着手条件は揃ったか"}
    Ready -- "不足・承認待ち" --> Ask["オーナーに確認<br/>起動しない"]
    Ready -- "揃った" --> Style{"主目的"}
    Style -- "COS オーケストレーターの開発" --> Dev["選択されたエージェント<br/>development"]
    Style -- "COS Memory の AIDD 開発" --> ProductManager["オーナー指定のAIDD親 Manager"]
    Style -- "独立レビュー" --> Review["選択されたエージェント<br/>review"]
    Style -- "調査" --> Research["選択されたエージェント<br/>research"]

    Dev --> Return["COS オーケストレーター<br/>返却確認・Done when 照合"]
    Review --> Return
    Research --> Return
    ProductManager -. "途中で判断待ち" .-> Waiting["AIDD の判断待ち<br/>オーナーへ"]
    Return --> OwnerOut["オーナーへ<br/>成果・未達・未検証を報告"]
```

- COS オーケストレーターは `~/.cos` を作業ルートとして始め、対象プロジェクトと委任方法を選ぶ。このリポジトリの COS Memory の AIDD 台帳・チケットはオーナーが指定した一つの親 Manager セッションが担当し、COS開発担当とは別の役割
- この起動器はスキル名や対象領域による禁止を行わない。`.aidd/scripts/pi-manager.sh` は別の AIDD 再開経路として残す
- 途中で不可逆な操作の承認やオーナー判断が必要なら作業を止める

## スタイルの選択

| 主な成果 | `--style` | 既定の変更範囲 |
| --- | --- | --- |
| COS オーケストレーターの実装・不具合修正 | `development` | 指定した所有ファイル |
| 差分・文書・計画の独立判定 | `review` | 変更なし |
| 原資料と実装の照合・根拠の収集 | `research` | 変更なし |

- 分類はオーケストレーターが依頼の成果で判断し delegate は自然文からスタイルを自動推測しない
- 実装とレビューの両方が必要なら開発を先に依頼し 別セッションで独立レビュー
- AIDD の開発はオーナー指定の親 Manager が現行ルールと4役の手順を維持する。COSオーケストレーター開発は独立した委任経路であり、AIDD Managerの役割を代行しない
- チケット外のレビュー・調査は AIDD のキューやチケット状態を変更しない

## brief

Goal・Context・Constraints・Done when の定義・作成・着手前と完了時の照合は `~/src/agent-skills/work-brief` を唯一の正本とし、この文書には複製しない。旧Pi環境に残る `.pi/skills/task-brief/` は互換用の非正本であり、存在を前提にしたり新規導入したりしない。情報不足で判断が変わる場合はオーナーに確認し、未確認を補わない。

## 起動

汎用の契約は `delegate` で、設定順に選ばれたエージェントへ必須4引数と任意の style を渡す。`python3 -m cos_orchestrator.pi_delegate` は同じ引数契約を使う互換入口で、明示上書きがなければエージェントを `pi` に固定する。

```sh
PYTHONPATH=src python3 -m cos_orchestrator delegate \
  --style research \
  --goal 'COS オーケストレーターの返却手順の事実と未決事項を整理する' \
  --context '既存の委任・返却資料と実装' \
  --constraints '読み取り専用 実ログを読まない 外部送信しない' \
  --done-when '根拠をファイル:行で示し 未確認事項を分けて返す'
```

- `--agent` は明示指定で上書きでき、通常は `[projects.<ID>]` → `[functions.delegate]` → `[functions.default]` → `[default]` の順で選ぶ。Task Workspaceでは保存済みproject IDsを使う。`--model`・`--effort` は選択結果を上書きする
- `--style` は任意。指定時は `$COS_HOME/local/styles/<style>.md`（既定 `~/.cos/local/styles/`）を読む。frontmatterなしならスタイルのパスをプロンプトへ添える。既存の `pi_skill` frontmatter は互換性のため維持し、必要なスキルファイルをローカル・対象リポジトリから解決する。Piでリポジトリ内スキルを使う場合のみ `/skill:<name>` を先頭に付け、他のエージェントにはスキルファイルのパスを示す
- 原本の選択基準と受け手への指示は `config/orchestrator/styles/<style>.md`、COS固有の起動・返却条件は `config/orchestrator/delegation.md`。利用者端末の既存形式・frontmatterは変更しない
- `--workspace <絶対パス> --repo-alias <別名>`を指定した場合は`docs/orchestrator/workspace-context-contract.md`に従い タスクの初回briefとworktreeの同一性を照合してから選択エージェントへ渡す 新規作成時は登録元の未コミット差分を拒否 未指定時は現在の作業ツリーで起動
- Workspaceモードは起動前に排他的な予約を作り 成功した選択エージェントのセッションIDをタスクに記録 起動結果が不明なら予約を保持して照合まで再試行しない。オーケストレーターが返却を収集しDone whenを照合するまでOverviewを完了扱いにしない。自動監視と実エージェント起動のE2Eは未検証
- 選択エージェントのセッションが完了したら `PYTHONPATH=src python3 -m cos_orchestrator collect --workspace <絶対パス> --session <セッションID>` で返却を保存する。表示された私的な返却ファイルを読み 根拠を照合したオーケストレーターが `python3 -m cos_orchestrator verify --workspace <絶対パス> --session <セッションID> --done-when-met yes|no --evidence '<根拠>'` を実行する。`collect` 後は `awaiting_verification`、`verify` 後は判定に応じて `completed` または `blocked`。返却未収集なら検証できず、自動監視は行わない。旧 `pi_task_return` コマンドは互換入口。
- 起動時の `git status --short --untracked-files=all` をプロンプトに添付し 既存変更の保護を明示する
- 4要素の欠落・空欄・未知のスタイル・指定されたスタイルまたは frontmatter が参照するスキルの欠落・Git 状態取得失敗では起動しない
- レビューと調査の読み取り専用はスタイル・スキルの指示上の制約であり、選択エージェントのツール権限では強制されない
- 不可逆な操作の承認と既存変更の保護は共通。COS オーケストレーターの開発では `AGENTS.md`・`.aidd/tickets/COS-001.md` と `config/orchestrator/delegation.md`、COS Memory の開発では AIDD Manager が `AGENTS.md` とAIDD固有ルールを参照する（両者の役割・台帳・検証例外を混ぜない）
- 起動後は `orca agent list` と `orca agent read` で返却・未検証を確認する
- `.aidd/scripts/pi-manager.sh [--model provider/model] [--] [指示]` は AIDD 専用の再開入口。モデル省略時は `openai/gpt-6.1-terra`、指定時はタブ名にモデル識別子を付ける。`--` の後は `-` で始まる指示も渡せる
- Claude で再開する場合：既存 Manager と同時稼働しないことを確認し Orca で新規セッションを開き `AGENTS.md` → 台帳 `.aidd/README.md` の「キュー」「次の一手」→ 引き継ぎの順に読む
