# AIDD-064：`ct build` で長い発言と親を作り 日次上限の続きから再開する

- Status：DONE
- Type：feature
- 重さ：normal
- Manager：Hermes 親 Manager
- Implementer / Reviewer（別の担当）：Pi 作業セッション / 別の Pi レビューセッション
- 関連する仕様 / 依存するチケット：`docs/memory/conversation-tree-detailed-design.md` CT-DD-03・CT-DD-08、CT-IMPL-02 / AIDD-063
- 目的 / 現状と期待する動作：取込後の長い葉は未要約のままで親も未完成 → `ct build` で必要な要約と連結を進め 日次上限・利用上限の後も次回継続できる
- 非対象：CT-IMPL-03〜06、実モデル初回呼出、本番DBへの取込、設定変更、push
- 変更可のファイル / 変更禁止のファイル：変更可 `src/cos_memory/conversation/`、`src/cos_memory/cli.py`、`src/cos_memory/config.py`、`src/cos_memory/learn.py`、`tests/memory/test_ct_*.py`、必要最小限の `tests/memory/test_learn.py`、`src/cos_memory/__init__.py` / 変更禁止 `README.md`、`AGENTS.md`、COS オーケストレーター関連の未コミット資料、本番DBと本番設定
- 受け入れ条件：
  - 短い葉と512バイト以下の親はモデルなしで生成し 長い葉と親はMock実行役で512バイト以下の1行に要約できる
  - `ct build --dry-run` は書込み・モデル呼出なしで見積もりを表示し 通常実行は上限・利用上限で停止しても未処理を保持し 次回に続けられる
  - `learn` と会話要約は日次トークン予算を共有し 利用上限は失敗回数に含めず 失敗・再試行の状態が記録される
- 検証コマンド / 想定する結果 / 証拠の保存先：`PYTHONPATH=src python3.15 -m unittest tests.memory.test_ct_tree tests.memory.test_ct_budget` が成功（RED→GREEN の証拠は返却に記載）。全件 `./check.sh` はバッチ後段
- ユーザー承認が必要な判断 / 既存の承認：2026-11-26 「1を完了してください」で CT-IMPL-02〜06 の実装を指示。実モデル初回実行・本番DB取込・本番設定変更・push はこの指示に含めない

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

Pi 作業担当が `ct build` の本文取得・要約・上限・再試行を実装。Manager が関連58件成功・差分の空白検査を確認。独立レビュー2周の最後に残った R6 はモデルなし処理に絞って修正し、対象の回帰テストで省略ノード・親連結と未要約の保持を確認。全件確認はバッチ後段へ延期。実モデル・本番DBは未使用。

## 延期した確認

実モデルと本番データによる確認は未承認。Mock と一時DBで確認する。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MAJOR | `build.py` の予算・回数でモデル不要の後続処理まで止まり得る | Pi が修正 | 2周目で解消を確認 | 1 |
| R2 | MAJOR | `--retry-failed` 不在と3連続失敗時の終了コード不一致 | Pi が修正 | 2周目で解消を確認 | 1 |
| R3 | MAJOR | 要約ノードに実行役の記録がなく失敗の内訳も不足 | Pi が修正。CLI の種別表示は追加確認 | 2周目で記録を確認 | 1 |
| R4 | MAJOR | dry-run の対象件数・親の入力見積りに不一致 | Pi が修正 | 2周目で概ね解消を確認 | 1 |
| R5 | 要確認 | 初回の短い葉の指摘は固定ハッシュと既存ノード登録の前提を混同 | コード変更不要 | 2周目で前提違いと確認 | 0 |
| R6 | MAJOR | provider=none 時に CLI が即時成功し、モデルなしで作れる省略ノードも止まる。build_tree 内も未処理の長い葉で停止 | Pi が両方を修正 | Manager が回帰テストと該当差分を確認。3周目レビューなし | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-26 | 起票 → READY | Hermes 親 Manager | オーナーが会話木の利用機能を完了するよう指示 |
| 2026-11-26 | READY → IN_PROGRESS | Hermes 親 Manager | Pi に CT-IMPL-02 の実装を委任 |
| 2026-11-26 | IN_PROGRESS → IN_REVIEW | Hermes 親 Manager | Pi の再実装を受領・対象55件成功 |
| 2026-11-26 | IN_REVIEW → DONE | Hermes 親 Manager | 2周の独立レビュー、R6の限定修正と対象58件の合格。全件確認はバッチ後段 |

## 完了判定

受け入れ条件3件を対象テスト・Mock と一時DBの動作で判定。独立レビュー2周を実施し、最終指摘R6を限定修正・回帰試験で確認。バッチ全724件成功、版0.11.0。実モデルと本番DBの確認は未実施。今回のオーナー指示でバッチ単位の区切りコミットを行う。
