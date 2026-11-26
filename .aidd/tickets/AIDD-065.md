# AIDD-065：`ct view` と `ct index` から会話の枝を見つけて project で辿る

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Pi 親 Manager
- Implementer / Reviewer（別の担当）：Pi 作業セッション / 別の Pi レビューセッション
- 関連する仕様 / 依存するチケット：`docs/memory/conversation-tree-detailed-design.md` CT-DD-04・05・07・08、CT-IMPL-03 / AIDD-064
- 目的 / 現状と期待する動作：会話の葉と要約は作れるが、入口の view と index がなく project ごとの枝を読めない → `ct view --refresh` と `ct index --write` を通して辿れる
- 非対象：CT-IMPL-04〜06、実モデル、本番DB・本番設定、push
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/conversation/`、`src/cos_memory/cli.py`、`tests/memory/test_ct_view.py`、`tests/memory/test_ct_index.py`、必要最小限の `tests/memory/test_ct_expand.py` / 変更禁止 `README.md`、`AGENTS.md`、`.aidd/tickets/`、COS 開発資料、本番DBと本番設定
- 受け入れ条件：
  - `ct view --refresh` で親が生成済みの枝だけを新しい側優先で縮約し、範囲の欠落・重複がない view を保存する。`ct view` で最新の view を読める
  - `ct index --write` が最新 view・件数・未要約・使い方と直近の葉を上限内の `index.md` に原子的に書き、引数なしでは DB 由来を表示する
  - `ct expand --project ID` は `none`・非該当枝を省き、`unknown` は残し、混在する枝を子へ展開して該当発言を辿れる
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3.15 -m unittest tests.memory.test_ct_view tests.memory.test_ct_index tests.memory.test_ct_expand` 成功。RED→GREEN と入力DB・一時 home の Mock 自動 E2E を返却に記録。全件 `./check.sh` は会話木バッチ後段
- ユーザー承認が必要な判断 / 既存の承認：2026-11-26 「1を完了してください」で CT-IMPL-02〜06 の実装を指示。実モデル初回実行・本番会話取込・本番設定変更・push は含めない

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

Pi が view・index・project 展開を実装。独立レビュー1周の R1〜R5 は修正済み、再レビューは未実施。2026-11-26 Pi Manager が対象11件を再実行し、一時 home の CLI 回帰1件で `ct expand --project` が空出力となる失敗を再現。Pi が fixture の project 不一致を修正し R4 回帰を追加、対象12件成功。R1〜R3・R5 の回帰を追加し、view の改行込みサイズ計算を修正。対象16件成功。別 Pi による独立再レビューで R1〜R5 解消・BLOCKER 0件・MAJOR 0件。成果物は未コミットの作業ツリー。

## 延期した確認

実モデル・本番DBの確認は未承認のため行わない。2026-11-26 にバッチ全724件成功、版0.11.0。今回のオーナー指示でバッチ単位の区切りコミットを行う。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | BLOCKER | `view.py` が保存済み view を読まずに全件から作り直す | 修正 | 解消 | 1 |
| R2 | MAJOR | `cli.py` の WriterLock が保存前に外れ、view 保存にも明示的な一括トランザクションなし | 修正 | 解消 | 1 |
| R3 | MAJOR | `index.py` の直近行に葉の `line` がなく、固定部が上限を超えても出す | 修正 | 解消 | 1 |
| R4 | MAJOR | `expand.py` の project 判定で葉の none/非該当を省かず、members の規則版を区別しない | 修正 | 解消 | 1 |
| R5 | MAJOR | `view.py` のサイズ計算が改行を含まず目標まで縮約しない。test_ct_view の due/縮約検証が実経路を覆わない | 修正 | 解消 | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-26 | 起票 → READY | Hermes 親 Manager | AIDD-064 完了後に CT-IMPL-03 を起票 |
| 2026-11-26 | READY → IN_PROGRESS | Hermes 親 Manager | Pi 実装を委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Hermes 親 Manager | 対象10件成功、独立レビューへ |
| 2026-11-26 13:10 | IN_REVIEW → IN_PROGRESS | Pi 親 Manager | 引き継ぎ後 CLI 回帰の失敗を再現し限定修正を委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Pi 親 Manager | 修正と差し戻し回帰を受領、対象16件成功 |
| 2026-11-26 | IN_REVIEW → DONE | Pi 親 Manager | 独立再レビュー重大指摘0件、対象16件成功。全件はバッチ末尾 |

## 完了判定

受け入れ条件3件を対象16件・一時 home CLI 回帰・独立レビュー2周で確認。バッチ全724件成功。実モデル・本番 DB は未検証。
