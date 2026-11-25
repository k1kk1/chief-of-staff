# AIDD-062：会話木の実装チケットへ分けられる手順と判定を詳細設計で読める（詳細設計）

- Status：DONE
- Type：docs
- 重さ：normal
- Manager：Claude Code の親セッション（2026-11-25 Hermes から引き継ぎ）
- Implementer / Reviewer（別の担当）：aidd_dev_mid / aidd_reviewer
- 関連する仕様 / 依存するチケット：詳細設計 v1.5 / AIDD-061 の DONE と AIDD-057・058 の `main` 統合の後に READY
- 目的：データ形式・アルゴリズム・CLI・テストを決め 実装チケットを利用者の操作で切り出す
- 現状：詳細設計なし
- 非対象：コードの変更・実装チケットの起票（この文書のレビュー後に1件ずつ）・モデル品質の評価
- 変更可のファイル / 変更禁止のファイル：変更可 `docs/cos-memory-conversation-tree-requirements.md`（CT-GAP-03 の状態だけ）・`docs/cos-memory-conversation-tree-detailed-design.md`（新規）・`docs/ai-companion-detailed-design-v1.0.md`（新規文書への参照と要件の版 v1.6 への更新だけ） / 変更禁止 その他
- 受け入れ条件：
  - 下の節 8件が CT-DD-01〜08 の見出しで載る（`grep -cE '^## CT-DD-[0-9]{2}'` が8）
  - CT-BD-01〜08 がすべて参照される（`grep -oE 'CT-BD-[0-9]{2}' … | sort -u | wc -l` が8）
  - 実装の順序の各項目に 利用者の操作・確認コマンド・入力元の CT-FR が載る（`grep -cE '^\| CT-IMPL-[0-9]{2} \|'` が3以上で 全行に `CT-FR-` がある）
- 検証コマンド：上の `grep` を `docs/cos-memory-conversation-tree-detailed-design.md` に実行
- ユーザー承認が必要な判断 / 既存の承認：schema の更新・実モデルでの要約・Hermes の設定変更は実装時に承認が必要

## 書く節

| ID | 節 | 書く内容 |
| --- | --- | --- |
| CT-DD-01 | 保存形式 | 会話・連番・ノード・参照・view の表 schema 8 からの移行 控え |
| CT-DD-02 | 取込 | 同じ発言の重複・圧縮要約の混入・切り詰めの扱い 冪等性 |
| CT-DD-03 | 木の生成 | 葉と親の規則 バイト数の上限 未生成・失敗・超過時の再試行 |
| CT-DD-04 | view | 縮約の順序と同率の規則 閾値 保存と再読込 途中の欠落の検出 |
| CT-DD-05 | 展開と検索 | 枝・元の発言・知識・原ログへの展開 知識の検索 参照切れの表示 |
| CT-DD-06 | 振り分け | 会話木と知識DBの判定規則 反対側へ切り替える条件 |
| CT-DD-07 | CLI と接続 | コマンド・終了コード・`index.md`・Hermes 等への接続 |
| CT-DD-08 | テストと計測 | 単体・Mock の自動 E2E 応答時間・トークン・件数・失敗数（`AGENTS.md` の検証の範囲） |

## 質問

回答：A（2026-11-25 オーナー「A」）

短い発言（512バイト以下の目安）は 同じ文を葉の1行として COS の DB に残してよいか（CT-GAP-03 の例外 提示後に追記）

- A（推奨）：残す OptChat の原案と同じ 要約の費用がかからず 元の会話が消えても内容が残る
- B：残さない 短い発言も要約する モデルの呼び出しが増える（4日分で user 117件・assistant 26件）

## 根拠

- 縮約の順序：`due = (T - last) / 2^l` ペアの終端から測り 同率は古いペア 始端から測ると順序が変わる（gist §3.2）
- 重複：Hermes の DB は 3,500行に対し `message_uid` は3,094種 圧縮の要約は本文の接頭辞で11行 `_compressed_summary` で12行（2026-11-25 計測）→ 行の順序だけで連番を振ると同じ発言が二重になる
- 512バイト以下：user 125件中117件・assistant 129件中26件・tool 1,989件中509件 → 発言だけなら要約が必要な葉は111件
- 閾値は COS では未検証 計測してから決める
- OptChat・pi-optchat のプロンプトとコードはコピーせず 参考の版→抽象仕様→独自実装・テストの記録を残す（推奨案 Hermes と同じ扱い ライセンスは未確認）

## 段階

- [x] 執筆
- [x] 内容レビュー
- [x] 同期確認

## 作業・検証の結果

- 成果物：`docs/cos-memory-conversation-tree-detailed-design.md`（v0.1）・詳細設計 v1.5（参照と要件の版の表記だけ）・会話木の要件（CT-GAP-03 の状態）
- 受け入れ条件：`grep` 4件を Manager が実行（8・8・6・0）
- 縮約の式：Manager が2進カウンタの push と3,000ステップ照合 最後の発言 3,000・終端の次 241・始端 241 が一致
- 未検証：書き込み中の Hermes の DB の読み取り・採用規則と委任の識別・要約の費用・Hermes への接続
- CT-FR-03 の限界：`learn` は管理役の会話から知識を作らない 現状で知識から会話木の葉へは戻れない（原ログの出所は示す）

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| M1 | MAJOR | 縮約の式の終端が1つずれる（Manager が計算で確認） | 最後の発言に修正 | 解消 | 1 |
| M2 | MAJOR | 読み取り系が先だと控えなしで移行 | 移行の入口で控え | 解消 | 1 |
| M3 | MAJOR | 取込後に版が増えると要約・展開の本文がずれる | `content_hash` で版を固定 | 解消 | 1 |
| M4 | MAJOR | CT-IMPL-05 の E2E が後続の機能を使う | テストを分割 | 解消 | 1 |
| N1 | MINOR | 控えを `_open_db` の2経路の両方に入れる `backups` がなければ作る | CT-IMPL-01 へ引き継ぎ | - | 0 |
| N2 | MINOR | `test_ct_expand` の範囲を CT-IMPL-01 と 03 で分ける | CT-IMPL-01 へ引き継ぎ | - | 0 |
| N3 | MINOR | `schedule run` から `ct sync` を呼ぶテストがない | CT-IMPL-06 へ引き継ぎ | - | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-25 | 起票 → BACKLOG | Claude Code の親 Manager | オーナー指示 AIDD-061 待ち |
| 2026-11-25 | BACKLOG → WAITING_DIRECTOR | Claude Code の親 Manager | 061 完了 短い発言の扱いの回答待ち |
| 2026-11-25 | WAITING_DIRECTOR → IN_PROGRESS | Claude Code の親 Manager | オーナー「A」 aidd_dev_mid へ執筆を委任 |
| 2026-11-25 | IN_PROGRESS → IN_REVIEW | Claude Code の親 Manager | 執筆の返却を受領 |
| 2026-11-25 | IN_REVIEW → DONE | Claude Code の親 Manager | 独立レビュー2周 BLOCKER・MAJOR 0件 |
