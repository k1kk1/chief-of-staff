# COS オーケストレーターから Pi への作業別委任

**COS オーケストレーター（現在の実行役は Hermes）がオーナーの依頼を開発・レビュー・調査に分類し 4要素の brief を渡して Pi セッションを起動**

`.hermes/skills/pi-delegation/SKILL.md` は COS オーケストレーターの委任手順 `.hermes/styles/` は選択基準と Pi スキルへの対応 `.pi/skills/` は Pi の実行手順の正本
Hermes のメモリと自動作成スキルは `~/.hermes/` に置き このリポジトリの `.hermes/` へは書かない

## 依頼から返却までの導線

```mermaid
flowchart TB
    OwnerIn["オーナー<br/>目的・条件を相談"] --> HermesIn["COS オーケストレーター（Hermes）<br/>分類・4要素の brief"]
    HermesIn --> Ready{"着手条件は揃ったか"}
    Ready -- "不足・承認待ち" --> Ask["オーナーに確認<br/>起動しない"]
    Ready -- "揃った" --> Style{"主目的"}
    Style -- "COS オーケストレーターの開発" --> PiDev["Pi 実装<br/>pi-management-dev"]
    Style -- "COS Memory の AIDD 開発" --> ProductManager["オーナー指定の親 Manager<br/>今回は Pi"]
    Style -- "独立レビュー" --> Review["Pi レビュー<br/>pi-review"]
    Style -- "調査" --> Research["Pi 調査<br/>pi-research"]

    PiDev --> HermesOut["COS オーケストレーター（Hermes）<br/>返却確認・Done when 照合"]
    Review --> HermesOut
    Research --> HermesOut
    ProductManager -. "途中で判断待ち" .-> Waiting["AIDD の判断待ち<br/>オーナーへ"]
    HermesOut --> OwnerOut["オーナーへ<br/>成果・未達・未検証を報告"]
```

- COS オーケストレーターは `~/.cos` を作業ルートとして始め、対象プロジェクトと委任方法を選ぶ。このリポジトリの COS Memory の AIDD 台帳・チケットはオーナーが指定した一つの親 Manager セッションが担当する（今回は Pi）
- この起動器はスキル名や対象領域による禁止を行わない。`.aidd/scripts/pi-manager.sh` は別の AIDD 再開経路として残す
- 途中で不可逆な操作の承認やオーナー判断が必要なら作業を止める

## スタイルの選択

| このリポジトリでの主な成果 | `--style` | Pi のスキル | 既定の変更範囲 |
| --- | --- | --- | --- |
| COS オーケストレーターの実装・不具合修正 | `development` | `pi-management-dev` | 指定した所有ファイル |
| 差分・文書・計画の独立判定 | `review` | `pi-review` | 変更なし |
| 原資料と実装の照合・根拠の収集 | `research` | `pi-research` | 変更なし |

- 分類は Hermes が依頼の成果で判断し スクリプトは自然文から自動推測しない
- 実装とレビューの両方が必要なら開発を先に依頼し 別セッションで独立レビュー
- AIDD の開発はこのリポジトリの現行ルールと4役の手順を維持する Pi Manager を選んだときの worker は Pi の別セッション 起動器に特定領域の禁止は置かない
- チケット外のレビュー・調査は AIDD のキューやチケット状態を変更しない

## brief の4要素

`task-brief` は既存の `~/src/agent-skills/work-brief` の Goal・Context・Constraints・Done when に対応する Pi 用スキル

- Goal：対象と届ける結果
- Context：原資料と現在の状態
- Constraints：変更禁止の範囲・既存差分・外部送信などの境界
- Done when：確認できる完了条件と確認方法

不足があり判断を変える場合はオーナーに確認し 未確認を補わない

## 起動

```sh
PYTHONPATH=src python3 -m cos_orchestrator.pi_delegate \
  --style research \
  --goal 'COS オーケストレーターの返却手順の事実と未決事項を整理する' \
  --context '.hermes.md と src/cos_orchestrator/task_workspace.py' \
  --constraints '読み取り専用 実ログを読まない 外部送信しない' \
  --done-when '根拠をファイル:行で示し 未確認事項を分けて返す'
```

- launcher は `.hermes/styles/<style>.md` の `pi_skill` と `.pi/skills/<pi_skill>/SKILL.md` の存在を確認して `orca agent launch --agent pi` へ `/skill:` と4要素を渡す
- `--workspace <絶対パス> --repo-alias <別名>`を指定した場合は`docs/orchestrator/workspace-context-contract.md`に従い  タスクの初回briefとworktreeの同一性を照合してからPiへ渡す  新規作成時は登録元の未コミット差分を拒否  未指定時は従来どおり現在の作業ツリーで起動
- Workspaceモードは起動前に排他的な予約を作り  成功したPiセッションIDをタスクに記録  起動結果が不明なら予約を保持して照合まで再試行しない  Hermesが終了後に返却を収集しDone whenを照合するまでOverviewを完了扱いにしない  自動監視と実Pi起動のE2Eは未検証
- Pi が `done` になったら `PYTHONPATH=src python3 -m cos_orchestrator.pi_task_return collect --workspace <絶対パス> --session <PiセッションID>` で返却を保存する。表示された私的な返却ファイルを読み 根拠を照合した Hermes だけが `python3 -m cos_orchestrator.pi_task_return verify --workspace <絶対パス> --session <PiセッションID> --done-when-met yes|no --evidence '<根拠>'` を実行する。`collect` 後は `awaiting_verification`、`verify` 後は判定に応じて `completed` または `blocked`。返却未収集なら検証できない。自動監視は行わない。
- 起動時の `git status --short --untracked-files=all` を brief に添付し 既存変更の保護を明示する
- 4要素の欠落・空欄・未知のスタイル・スタイル定義や Pi スキルの欠落・Git 状態取得失敗では起動しない
- レビューと調査の読み取り専用はスキルの指示上の制約 Pi のツール権限で強制されない
- 不可逆な操作の承認と既存変更の保護は共通。COS オーケストレーターの開発では `.hermes.md` と `.aidd/tickets/COS-001.md`、COS Memory の開発では `AGENTS.md` の AIDD 防護柵・固有ルールを参照する（両者の役割・台帳・検証例外を混ぜない）
- 起動後は `orca agent list` と `orca agent read` で返却・未検証を確認する
- 以前の `.aidd/scripts/pi-manager.sh` は AIDD 専用の再開互換として残す
