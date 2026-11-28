# AIDD-083：フォルダを登録し全会話の取込を選ぶ

- Status：DONE
- Type：feature / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 目的：コマンドで project のフォルダを追加・一覧・削除し、明示的なフルアクセスで未登録の会話も取り込む
- 方針：`project add <id> <path...>` / `project list` / `project remove <id>` と `access full|registered`。既定は登録制。フルアクセス時は cwd の Git root または安定した最上位フォルダに基づき識別子を決め、既存 project と重複しない方法で永続的に分離する。root 不明は正規化 cwd ごと、cwd 不明はログの安定 ID ごとに別 project とし、後から project add で登録 project に会話と知識をまとめ直せるようにする
- 制約：秘匿化・project 分離・取消を維持。従量課金禁止・日次上限維持・既存データ消去禁止。本番DB変更前に控え。既存の AGENTS.md / CLAUDE.md の無断変更禁止
- 所有範囲：`src/cos_memory/` と関連 `tests/memory/`・必要資料。ただし同時作業の `src/cos_memory/distribute.py` と `tests/memory/test_distribute.py`・078資料は除く。AGENTS.md・台帳・チケット・本番は Manager のみ
- 受け入れ条件：
  1. project add/list/remove とアクセス切替、root 不明時の cwd・ログID 別取込、登録後の会話・知識の統合を単体/Mock テストで確認し、`./check.sh` 成功
  2. 本番でフルアクセス有効化後に隔離ログを取り込み直し、log_sources の quarantined（unresolved_project）が0件（件数記録）
  3. AGENTS.md の許可範囲を更新、commit・push・git status クリーン
- 承認：2026-11-28 オーナーが全 project の会話 digest をサブスクリプション内で学習へ渡すこと・本番切替・取込と push を指示

## 段階

- [x] 計画
- [x] 実装
- [x] テスト
- [x] レビュー
- [x] バージョン更新
- [x] 統合確認
- [x] 届ける
- [x] 動作確認

## 作業・検証の結果

project add/list/remove・access切替・フルアクセス時の安定IDと再発見を実装。対象94件成功。オーナー回答に従う識別と登録後の統合を実装。担当報告では全868件成功（全件確認は Manager 担当のため以後は依頼しない）。独立レビュー MAJOR 1：部分統合で digest と知識・proposal の scope が不一致となる。移動 digest に対応する知識と proposal の scope を修正、対象4件成功（担当報告）。独立再レビュー重大指摘0件。共有知識を更新対象とする proposal は部分統合後に rejected となり得る既知の問題として残す（未テスト）。全966件成功。DB backup `/Users/kikki/.cos-memory/backups/companion-20261128T122844Z.sqlite3`、設定控え `config-pre-aidd083-20261128T122854Z.toml` 後に full を有効化。discover 新規36・resolved57、ingest 182 sources・1290 events・errors0、unresolved_project の未解決0件。AGENTS.md の許可範囲は既に反映済み。

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | 非Gitフォルダではcwdごとに別projectとなる | markerを基準に識別、曖昧は隔離 | 全会話を取り込めず重大指摘1件 | 1 |

## 質問

- 回答済み：root 不明は正規化 cwd ごと、cwd 不明はログの安定 ID ごとに別 project とする。後から登録 project に会話と知識をまとめ直せること。
- 背景：Git root・既存登録・project marker がない場合、同じ project の親子なのか別 project なのか特定できない。隔離のままでは「すべての会話」に届かない。
- 提案：cwd があれば正規化 cwd のハッシュ、なければログの安定IDを project ID にする。混同は避けるが、同じ project が複数に分かれる場合がある。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | READY → IN_PROGRESS | Manager | オーナー指示で着手 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象94件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | R1 修正依頼 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 非Git root 修正・対象99件成功 |
| 2026-11-28 | IN_REVIEW → WAITING_DIRECTOR | Manager | root 不明ログの取込と project 分離の両立について判断待ち |
| 2026-11-28 | WAITING_DIRECTOR → READY | Manager | オーナーが識別と後からの統合を決定 |
| 2026-11-28 | READY → IN_PROGRESS | Manager | オーナー回答を受け実装を再委任 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 実装返却・独立レビュー待ち |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | 部分統合時の scope 不一致を修正 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 部分統合修正返却・対象4件成功 |
| 2026-11-28 | IN_REVIEW → DONE | Manager | 全966件・本番取込成功、未解決0件 |

## 完了判定

受入条件の範囲を確認。共有知識を更新する proposal の部分統合時の既知問題は台帳に記録。
