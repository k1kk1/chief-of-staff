# AIDD-078：学習した手順をスキルとして公開・配布する

- Status：DONE
- Type：feature / 重さ：normal
- Manager：Pi / Implementer：aidd_dev_mid / Reviewer：aidd_reviewer
- 仕様：`docs/memory/requirements-v1.3.md` FR-23〜26・FR-30、既存の知識・スキル設計と実装
- 目的：反復可能な手順を SKILL.md 候補として生成・検証・自動公開し、新しいセッションに配布する。差分・訂正・無効化・履歴と巻戻しを仕様に従い扱う
- 制約：既存 AGENTS.md / CLAUDE.md を無断変更しない。従量課金・データ消去禁止。本番DB変更は事前バックアップ。判断が必要なら1問を Manager へ返す
- 所有範囲：Memory の skill・learn・配布関連の src/tests/docs。ただし他担当の `src/cos_memory/conversation/` と `tests/memory/test_ct_*.py`、`src/cos_memory/project_knowledge.py` と `tests/memory/test_project_knowledge_cli.py` は変更しない。台帳・チケットは Manager のみ
- 受け入れ条件：
  1. Mock learn で手順候補を SKILL.md として生成・検証・公開し、不正候補を隔離できる
  2. 標準位置への配布・差分確認・訂正/無効化・履歴と巻戻しを関連テストで確認
  3. 本番DBをバックアップして学習を実行し結果を記録、`./check.sh` 成功、commit。skill公開1件以上は2026-11-29オーナー指示により完了条件から外す。pushは他変更を含むため別途管理する。
- 承認：2026-11-28 オーナーが起票・実装・本番公開と push を指示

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

project scope の skill_new・skill_patch と検証・自動公開、履歴・rollback、明示 setup 後の managed 配布同期を実装。独立再レビュー重大指摘0件、全794件成功。控え `~/.cos-memory/backups/companion-20261128T073430Z.sqlite3`。本番 learn 30件で知識7件公開・20件学習なし・検証失敗3件・skill 0件。上限16,000字と根拠参照重複の修正後、managed projection を復旧（CONTEXT.md 6,312字）。global は既存方針どおり対象外。

## 延期した確認

2026-11-29 7時の定期learnは30件処理・公開17件・失敗0件。オーナー指示で同日、控え `~/.cos-memory/backups/companion-aidd078-manual-20261129T085946.sqlite3`（integrity_check ok）を作成し日次上限を維持して手動learnを1件実施。公開1件・失敗0件、前処理でingest 674イベントとtriage 54件を処理。直後の読取専用集計でskill公開は0件。skillの実公開は未達のまま、オーナー指示により完了条件から外して区切る。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | patch 入力超過時に未 import 例外名で NameError | 修正 | 再レビュー重大指摘0件 | 1 |

## 質問

- 質問：既存の `CONTEXT.md` 2,000字上限を16,000字に引き上げ、既存の公開知識とスキルを配布してよいか。
- 背景：本番には project の公開知識69件・本文計6,063字があり、既存2,000字上限では初回 projection 生成が失敗する。設定変更前から超過しており現在配布済み projection はない。全件保持方針と上限維持は両立しない。
- 提案：上限を16,000字へ引き上げる。将来も超過した場合の別形式化は実運用のフィードバックで検討する。
- 回答：2026-11-28 オーナーが16,000字への引上げを承認。FR-32 の短い常時注入から離れる点を既知の問題とし、上限に近づいたら見出し化へ切り替える条件を記録。skill 公開は明朝の定期実行で確認してよい。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-28 | READY → IN_PROGRESS | Manager | オーナー依頼で着手 |
| 2026-11-28 | IN_PROGRESS → IN_REVIEW | Manager | 対象101件成功 |
| 2026-11-28 | IN_REVIEW → IN_PROGRESS | Manager | R1 の修正を依頼 |
| 2026-11-28 | IN_PROGRESS → WAITING_DIRECTOR | Manager | 実本番の公開知識が既存配布上限を超過 |
| 2026-11-28 | WAITING_DIRECTOR → IN_PROGRESS | Manager | オーナーが16,000字への引上げを承認 |
| 2026-11-29 | IN_PROGRESS → DONE | Manager | 手動learn結果記録、skill実公開条件をオーナー指示で除外 |

## 完了判定

Mockでの実装・検証と本番learnの確認は完了。skillの本番公開は0件のままで未確認。
