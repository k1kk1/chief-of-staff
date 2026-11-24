# Hermes から Pi への作業別委任

**Hermes がオーナーの依頼を開発・レビュー・調査に分類し 4要素の brief を渡して Pi セッションを起動**

`.hermes/skills/pi-delegation/SKILL.md` は管理役の委任手順 `.hermes/styles/` は選択基準と Pi スキルへの対応 `.pi/skills/` は Pi の実行手順の正本
Hermes のメモリと自動作成スキルは `~/.hermes/` に置き このリポジトリの `.hermes/` へは書かない

## 依頼から返却までの導線

```mermaid
flowchart TB
    OwnerIn["オーナー<br/>目的・条件を相談"] --> HermesIn["Hermes（管理役）<br/>分類・4要素の brief"]
    HermesIn --> Ready{"着手条件は揃ったか"}
    Ready -- "不足・承認待ち" --> Ask["オーナーに確認<br/>起動しない"]
    Ready -- "揃った" --> Style{"主目的"}
    Style -- "開発" --> Manager
    Style -- "独立レビュー" --> Review["Pi レビュー<br/>pi-review"]
    Style -- "調査" --> Research["Pi 調査<br/>pi-research"]

    subgraph AIDD["開発経路：AIDD のみ"]
        Manager["Pi Manager<br/>aidd-dev-pi"] --> Assign["切り出し・担当ファイルの割当て"]
        Assign --> Worker["Pi worker<br/>実装・必要時の設計"]
        Worker --> DevReview["別の Pi reviewer<br/>独立レビュー"]
        DevReview --> Integrate["Pi Manager<br/>統合・確認・台帳更新"]
    end

    Integrate --> HermesOut["Hermes（管理役）<br/>返却確認・Done when 照合"]
    Review --> HermesOut
    Research --> HermesOut
    Manager -. "途中で判断待ち" .-> Waiting["WAITING_DIRECTOR<br/>作業を止めてオーナーへ"]
    HermesOut --> OwnerOut["オーナーへ<br/>成果・未達・未検証を報告"]
```

- Hermes はオーナーとの窓口とスタイル選択を担当し 開発の切り出し・worker 管理・統合・台帳更新は Pi Manager が担当する
- 開発 worker は `dev_mid`・`dev_junior` を使い `designer` は専門的な UI・UX・ビジュアル設計に限る
- 図の Pi reviewer は AIDD 開発サイクル内の独立レビュー `pi-review` は別目的のレビュー用 Pi セッションであり 自動的に二重起動しない
- 途中で不可逆な操作の承認やオーナー判断が必要なら作業を止める AIDD の判断待ちはチケットの `WAITING_DIRECTOR` に記録する

## スタイルの選択

| 依頼の主な成果 | `--style` / スタイル定義 | Pi のスキル | 既定の変更範囲 |
| --- | --- | --- | --- |
| 実装・不具合修正・AIDD 開発サイクル | `development` / `.hermes/styles/development.md` | `aidd-dev-pi` | チケットの所有ファイルと Manager の台帳 |
| 差分・文書・計画の独立判定 | `review` / `.hermes/styles/review.md` | `pi-review` | 変更なし |
| 原資料と実装の照合・根拠の収集 | `research` / `.hermes/styles/research.md` | `pi-research` | 変更なし |

- 分類は Hermes が依頼の成果で判断し スクリプトは自然文から自動推測しない
- 実装とレビューの両方が必要なら開発を先に依頼し 別セッションで独立レビュー
- AIDD の開発は既存の Manager と4役の手順を維持する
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
python3 scripts/pi-delegate.py \
  --style research \
  --goal '候補生成経路の事実と未決事項を整理する' \
  --context 'docs/ai-companion-detailed-design-v1.0.md と src/ai_companion/store/' \
  --constraints '読み取り専用 実ログを読まない 外部送信しない' \
  --done-when '根拠をファイル:行で示し 未確認事項を分けて返す'
```

- launcher は選択した `.hermes/styles/<style>.md` の `pi_skill` を読み `.pi/skills/<pi_skill>/SKILL.md` の存在を確認して `orca agent launch --agent pi` へ `/skill:` と4要素を渡す
- `--workspace <絶対パス> --repo-alias <別名>`を指定した場合は`docs/management/workspace-context-contract.md`に従い  タスクの初回briefとworktreeの同一性を照合してからPiへ渡す  新規作成時は登録元の未コミット差分を拒否  未指定時は従来どおり現在の作業ツリーで起動
- Workspaceモードは起動前に排他的な予約を作り  成功したPiセッションIDをタスクに記録  起動結果が不明なら予約を保持して照合まで再試行しない  Hermesが終了後に返却を収集しDone whenを照合するまでOverviewを完了扱いにしない  自動監視と実Pi起動のE2Eは未検証
- 起動時の `git status --short --untracked-files=all` を brief に添付し 既存変更の保護を明示する
- 4要素の欠落・空欄・未知のスタイル・スタイル定義や Pi スキルの欠落・Git 状態取得失敗では起動しない
- レビューと調査の読み取り専用はスキルの指示上の制約 Pi のツール権限で強制されない
- 防護柵と不可逆な操作の承認は `AGENTS.md` が優先
- 起動後は `orca agent list` と `orca agent read` で返却・未検証を確認する
- 以前の `scripts/pi-manager.sh` は AIDD 専用の再開互換として残す
