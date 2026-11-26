# AIDD-004：詳細設計 v1.0 の独立レビューと同期確認

- Status：DONE
- Type：docs
- 重さ：normal
- Manager：Claude Code（Opus 5.5）
- Implementer / Reviewer（別の担当）：Manager（執筆済み）/ aidd_reviewer 指摘の修正は aidd_dev_mid
- 関連する仕様 / 依存するチケット：`docs/ai-companion-detailed-design-v1.0.md` と上位3文書 依存：AIDD-001〜003
- 目的 / 現状と期待する動作：詳細設計 v1.0 は Manager が執筆し未レビュー 上位文書の修正後に矛盾がないことを確認する
- 非対象：上位文書の修正 実装
- 引き継ぎ（AIDD-001〜003 のレビューより）：詳細設計 §15 に OD-08 がない（basic:547）・OD-03 の文言差 / 詳細設計 冒頭の「正本」の用語を設計根拠:4 と整合 / §13.2 の AT-13「P1〜P4」の表記を上位（P1 収集・P4 全体）と整合 / AIDD-005 の結果（.aidd/research/p0-findings.md）を §3・§7.2・§15 へ反映
- 変更可のファイル / 変更禁止のファイル：変更可：`docs/ai-companion-detailed-design-v1.0.md`（修正担当のみ）/ 変更禁止：上位3文書
- 受け入れ条件：
  - 上位文書の「確定方針」を変えていない
  - BLOCKER・MAJOR が0件（修正は最大2周）
- 分割しない理由（受け入れ条件が3つを超える場合だけ）：なし
- 検証コマンド / 想定する結果 / 証拠の保存先：aidd_reviewer の指摘一覧 / BLOCKER・MAJOR 0件 / チケットの「独立レビューと修正の履歴」
- ユーザー承認が必要な判断 / 既存の承認：なし / 2026-11-19 修正プランの着手を承認

## 段階

- [x] 執筆
- [x] 内容レビュー
- [x] 同期確認

## 作業・検証の結果

- aidd_dev_mid：詳細設計を v1.1 へ更新（引き継ぎ3点 p0-findings の反映 §3・§5.1・§7.1・§7.2・§10.6・§11・§13・§15）上位3文書は無変更（md5 照合）
- Manager の判断（2026-11-19）
  - DD-05：P1 はセッションの project を最初に解決できた cwd で決定 イベントごとの cwd は保持 確定は P2
  - DD-06：1つの tool_result に複数の終了コードは順に保持 取込の境界をまたぐ場合は unknown
  - 担当の仮置き（DD-07 は token_usage_record・DD-08 は側ファイルを読まない・OD-09 は導入しない・hints.name はドット表記 等）を採用
  - herdr のソケット購読は常駐が必要なため P1 では使わず OD-02 で判断（確定方針「常駐なし」は不変）
  - ファイル名 -v1.0.md は参照への影響を避けて据え置き（中身の版は v1.1）

## 延期した確認

なし

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| 1周目 M1〜M7 | MAJOR | DD-05/06 未反映・未解決の扱いの矛盾・異常系の記録先・P1 の秘匿化範囲・head_hash の二重取込・INSERT OR IGNORE・safe_payload 未定義 | aidd_dev_mid が修正 | 2周目で全件解消 | 1 |
| 1周目 m1〜m10・m16・m18 | MINOR | 表記・要検証・設定・試験行など | 担当と Manager が修正 | 解消 | 1 |
| m11 | MINOR（P2） | マスク条件と例外が1行巨大出力で矛盾 outcome=unknown の安全側規則なし recurrence 単独が閾値未満 スキップ例のサンプリング評価なし done は未観測 | P2 着手前に対応 | - | 0 |
| m12 | MINOR（P2・P3） | step 1 が retry_wait と期限切れ leased を拾わない ロックなし LLM 呼出中の二重 lease skill_patch の全文と入力上限の不整合（read-before-write） | P2 着手前に対応 | - | 0 |
| m13 | MINOR（P3・P4） | project・curate が自動で回らない approve 後の再生成の起動主体 人の実行の担保（TTY）と protect の手段なし ~/.claude/skills は global のみ restore の退避 setup の取り消し | P3 着手前に対応 | - | 0 |
| m14 | MINOR | review/ は DB へ直接書かない と orchestrator.py の保存の矛盾 provider はテキスト入出力のみの明示なし | P2 着手前に対応 | - | 0 |
| m15 | MINOR | nice の二重 daily_token_budget の根拠 provider 候補に fake なし tier 別 model なし HOME の権限 0700 | P2 着手前に対応 | - | 0 |
| m17 | MINOR（P2） | persisted-output のプレビューは先頭のみ persistedOutputSize を byte_count に failed のときだけ側ファイルを読む余地 | P2 着手前に対応 | - | 0 |
| 2周目 N1〜N10 | MINOR | 試験行・orphan_exec の扱い・解消の記録・replay の整合ほか | Manager が §7.5・§13 に反映 | - | 1 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-19 | 起票 → READY | Manager | オーナーが修正プランの着手を指示 |
| 2026-11-19 | READY → IN_PROGRESS | aidd_dev_mid | AIDD-001〜003 完了 AIDD-005 の結果を反映 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW | Manager | 修正の返却を受領 |
| 2026-11-19 | IN_REVIEW → IN_PROGRESS | aidd_dev_mid | 1周目 MAJOR 7 件の修正 |
| 2026-11-19 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 2周目 BLOCKER・MAJOR 0 件 指定の MINOR を反映 |

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：満たす / aidd_reviewer の2周のレビュー / 0件 / aidd_reviewer / m11〜m15・m17 は P2/P3 着手前 / 上位3文書と p0 v0.2 に同期 / DD-05 の P1 仮決定で許可外 cwd のイベントが DB に入る（P2 で再判定）
