# AIDD-036：Mac の会話データから知識化する経路

- Status：WAITING_DIRECTOR
- Type：feature
- 重さ：normal
- Manager：Pi Manager
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別担当）
- 関連する仕様 / 依存：AIDD-033、AIDD-034、AIDD-027
- 目的：Mac 内の実会話を練習・効果検証に用い、隔離 DB への取込から定型化できない知見の生成まで実行する。
- 非対象：外部への実データ送信、課金、raspi の変更、global 隔離の解除。
- 変更可：本チケット、関連する実装・テスト・調査文書。既存のオーナー未コミット差分は保護。
- 受け入れ条件：単一会話を安全に選定し、新規隔離 DB へ保存する。外部送信なしで知識候補を生成・保存する。効果を検証し、未検証の範囲を明記する。
- 検証：対象 unittest、独立レビュー、統合確認、実データの隔離実行。
- 承認：オーナーは Mac 内会話の練習・効果検証への使用と作業継続を指示。raspi は将来の試験・本番用。

## 段階

- [x] 計画
- [ ] 実装
- [ ] テスト
- [ ] レビュー
- [ ] バージョン更新
- [ ] 統合確認
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

- オーナーの Apple FM 有効化後、公開 API による合成生成と合成候補保存が成功。対象10試験成功、独立レビュー重大指摘0件。記録：`docs/research/apple-fm-enabled-check.md`。
- OS サービスの通信と仮想環境の実効性は未検証。実会話をモデルに渡しておらず、知識化と効果検証は未実施。

- 実入力 DB・Triage 済み DB を新規の永続領域へそれぞれ sandbox snapshot。整合性検査成功、root/dir 0700・DB 0600。作成順に基づく保存先：入力 `/Users/kikki/.mac-private-db-preservation-pq__z4w8/sqlite-snapshot-h3b07dn9/snapshot.sqlite3`、Triage `/Users/kikki/.mac-private-db-preservation-pq__z4w8/sqlite-snapshot-w51dmkzr/snapshot.sqlite3`。別媒体へのバックアップは未実施。
- 実施前後に存在した元 DB・sidecar の fingerprint は一致。不在から新規作成された sidecar の有無は未検証。記録：`docs/research/mac-private-db-preservation.md`。

- 合成入力で FoundationModels の生成から候補保存を試作し、対象試験6件成功。拒否状態の transaction 指摘は独立検証で誤りと判明し、レビュー担当が撤回（重大指摘0件）。拒否状態は一時 DB の寿命内だけで確認し、恒久監査ではない。作業ツリー統合621件成功（2件 skip）。
- OS サービスを含む通信境界は未検証。実会話のモデル入力・知識候補の生成は未実施。

- FoundationModels の公開 API で固定合成入力の生成に成功。設定変更・手動ダウンロードは行っていない。過去の `modelNotReady` の原因と OS サービスの通信は未確認。実会話は生成モデルに渡していない。
- `scripts/apple_local_model_probe.swift` は固定合成入力専用。型検査と対象4試験成功、独立レビュー指摘0件。作業ツリー統合607件成功（2件 skip）。

- 実会話1件を格納した DB から固定 sandbox で Triage 完了。元 DB・sidecar fingerprint 不変、project digest 3件・review job 3件、global 各0件。結果 DB：`/var/folders/bk/9vw_ymfd79g4s6lg26jh7ch00000gn/T/mac-private-triage-snapshot-_n1bzadt/output/triage/triage.sqlite3`（一時領域のため永続保存は保証されない）。
- WAL backup の read snapshot 固定で複数ページの反復を修正し、合成試験18件成功・独立レビュー重大指摘0件。作業ツリー統合603件成功（2件 skip）。知識候補生成と効果検証は未実施。
- 当初、一般的なローカル推論器・モデルは未検出、FoundationModels は `modelNotReady` だった。その後の合成生成は成功したが、当初状態の原因とサービス側の通信境界は未確認。

- `scripts/mac_triage_trusted_launcher.py` は親 launcher に固定 policy を持つ合成専用経路。WAL backup と通信・読書き対照の対象試験5件成功。独立再レビュー重大指摘0件、作業ツリー統合585件成功（2件 skip）。実 DB 向けではない。

- 隔離 Triage の試作は2周修正後も、任意 sandbox profile の個別例外を排除できない重大指摘が残存。実 DB に適用せず、試作 `scripts/mac_private_triage.py` と `tests/test_mac_private_triage.py` は未コミット・使用禁止。
- 合成 DB コピー上の Triage と未 checkpoint WAL の backup は `tests/test_private_triage_stage.py`・`tests/test_triage_wal_snapshot.py` で確認。run log 試験の日付境界による偽失敗と WAL 試験の discover 時ハングを修正し、作業ツリー統合580件成功・2件 skip。Triage・知識生成の実データ適用は未実施。

- `scripts/mac_private_session_ingest.py` で Mac の実会話1件を通信拒否 sandbox 経由で新規隔離 DB に取込み、1697イベント保存。記録：`docs/research/mac-private-session-run.md`。保存先は `/tmp/mac-private-session-BTpXw2/isolated.sqlite`（一時領域のため永続保存は保証されない）。
- 独立再レビュー重大指摘0件、実取込報告の独立レビュー重大指摘0件。作業ツリー統合555件成功（2件 skip）。Triage・ローカル知識生成・効果検証は未実施。

- `scripts/mac_single_sandbox_ingest.py` で単一取込と sandbox を接続。合成試験で localhost 接続の許可・拒否対照、許可外読書き拒否、混在入力拒否、既存 DB 保持を確認。対象試験4件（1件 skip）。
- 独立レビュー BLOCKER・MAJOR 0件、MINOR 1件（process 許可範囲）。作業ツリー統合547件成功（2件 skip）。実会話、未試験の通信経路と知識生成は未検証。

- `scripts/mac_single_session_ingest.py` に単一入力のスナップショット・session 検証・新規 DB 限定を追加。合成試験6件成功。失敗時の部分 DB は削除せず残す。
- 独立再レビュー BLOCKER・MAJOR 0件。作業ツリー統合543件成功（1件 skip）。sandbox との接続、実会話取込、実データの安全性、知識生成は未検証。

- `scripts/mac_sandbox_trial.py` は合成 fixture 限定。Mac 上の対照試験で sandbox 外・通信許可時の localhost 接続成功と通信拒否時の接続失敗、範囲外書込の拒否を確認。インターネット経路・実データの安全性は未検証。
- 対象試験3件（1件 skip）、合成取込12 events。独立再レビュー BLOCKER・MAJOR 0件。作業ツリー統合537件成功（1件 skip）。

- `scripts/mac_single_session_trial.py` は固定された合成 fixture 一件だけを新規 DB に取り込む実験用経路。実データ用ではない。
- 対象試験6件成功。独立再レビュー BLOCKER・MAJOR 0件。作業ツリー統合534件成功。
- 当時は実データ取込、OS による通信遮断、ローカル生成器、候補の生成・保存と効果検証が未実施。global 隔離解除は禁止。
- 取込検討の経緯と残る安全条件：`docs/research/mac-conversation-ingest-trial.md`。

## 延期した確認

- 知識生成・保存、効果検証。実データの全経路・未知の通信経路の安全性。

## 質問

- 質問：Mac のローカル知識生成に Apple Foundation Models を優先し、必要なシステム設定の確認と、無料のモデル準備・ダウンロードに進んでよいか。
- 背景：質問時点では公開 API の状態が `modelNotReady` で、原因は未確定だった。その後、合成入力の生成に成功。会話データは外部に送らず、課金や実データのモデル入力は別途条件を確認する。
- 選択肢案：はい（推奨：設定状態と公開要件を確認し、必要なら無料モデルを準備）；いいえ（ローカルモデルの利用可能な別手段が得られるまで待つ）。
- 回答：2026-11-22 オーナー「はい」。Apple Foundation Models を優先し、必要な設定確認・無料モデルの準備を進める。会話の外部送信・課金は行わない。

### 追加の質問：OS サービスを含む通信隔離

- 質問：実会話を外部送信しないため、専用のオフライン仮想環境を準備・検証してよいか。
- 背景：呼出元の sandbox は OS サービスによる代理通信まで制御できない。現状はユーザーの通常通信を妨げず外部通信を遮断できる経路が未確認。仮想環境で FoundationModels が動くかも未検証。
- 選択肢案：はい（推奨：無料の専用環境を調査・準備し、まず合成データで確認）；いいえ（実会話のモデル入力は保留）。管理者認証・課金・既存環境の変更が必要な場合は別途確認する。
- 回答：オーナーが Apple FM を有効化。仮想環境の準備可否への回答は未取得。まず実データを使わず合成検証を進める。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-22 | IN_PROGRESS → IN_REVIEW → BLOCKED | Manager | 合成 fixture 限定経路を実装し独立再レビュー・統合確認。実データ用の安全境界とローカル生成器は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | 継続指示を受け OS 通信遮断と実データ用安全境界を検証 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 合成 sandbox 経路と対象試験を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | sandbox 合成試験と独立再レビュー完了 統合537件成功 実データ用境界と生成器は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | 継続指示を受け単一会話の選定・隔離取込の安全境界を実装 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 単一会話取込の合成試験を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | 単一入力の合成試験と独立再レビュー完了 統合543件成功 sandbox 接続と生成器は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | 継続指示を受け単一取込と sandbox の接続を合成データで検証 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 合成 sandbox 統合試験の結果を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | 独立レビュー重大指摘0件 統合547件成功 実データ用境界と生成器は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | 継続指示を受け実データ向け単一入力・sandbox 境界を実装 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 単一取込と sandbox の実データ向け経路・合成試験を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → BLOCKED | Manager | 独立レビュー重大指摘0件 実会話1件1697イベント保存 統合555件成功 Triage と生成器は未成立 |
| 2026-11-22 | BLOCKED → IN_PROGRESS | Manager | 継続指示を受け隔離 Triage 経路と合成検証を実装 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW | Manager | 合成 DB の隔離 Triage と対照試験を受領 独立レビュー待ち |
| 2026-11-22 | IN_REVIEW → REPLAN | Manager | 2周後も sandbox profile の信頼境界に重大指摘が残存 統合試験1件失敗 |
| 2026-11-22 | REPLAN → IN_PROGRESS | Manager | 信頼 launcher の合成試験と独立再レビューが完了 実 DB 向けの限定経路に継続 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW → IN_PROGRESS | Manager | 実 Triage 3 digest・3 job を確認し ローカル知識生成の実現可能性を調査 |
| 2026-11-22 | IN_PROGRESS → WAITING_DIRECTOR | Manager | 利用可能なローカルモデルがなく FoundationModels の準備・選定について確認 |
| 2026-11-22 | WAITING_DIRECTOR → IN_PROGRESS | Manager | オーナーが Apple Foundation Models の設定確認・無料モデル準備を承認 |
| 2026-11-22 | IN_PROGRESS → IN_REVIEW → REPLAN | Manager | 合成候補保存の独立レビュー2周後も transaction 境界に重大指摘が残存 |
| 2026-11-22 | REPLAN → IN_PROGRESS | Manager | transaction の独立検証とレビュー担当の指摘撤回により合成候補保存を確認 |
| 2026-11-22 | IN_PROGRESS → WAITING_DIRECTOR | Manager | OS サービスを含む通信隔離経路が未成立 専用仮想環境の準備を確認 |
| 2026-11-22 | WAITING_DIRECTOR → IN_PROGRESS | Manager | オーナーが Apple FM を有効化 合成データの利用可能性を確認 |
| 2026-11-22 | IN_PROGRESS → WAITING_DIRECTOR | Manager | 合成生成・保存と独立レビュー完了 実会話用の仮想通信隔離について回答待ち |

## 完了判定

未完了。実データの知識化・効果検証は未実施。
