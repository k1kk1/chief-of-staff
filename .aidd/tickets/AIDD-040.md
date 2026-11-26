# AIDD-040：project 知識の次セッション向け読出し

- Status：取り下げ
- Type：feature
- 重さ：normal
- Manager：Pi
- Implementer / Reviewer：aidd_dev_mid / aidd_reviewer（別 worker）
- 関連：要件定義 §4.6 詳細設計 §9 AIDD-039
- 目的：指定 project の公開知識と出所参照を次の開発セッションへ渡す
- 非対象：global 配布 モデル生成 DB 書込み 実データ読取の自動実行
- 受け入れ条件：指定 DB を読み取り専用で開き project 知識・出所参照を表示
- 受け入れ条件：別 project・global・失効知識を含めず不正入力は拒否
- 受け入れ条件：出所参照の未検証範囲を表示し 次セッションで利用できる
- 検証：オーナー指示により完成まで統合テスト禁止 単体・Mock 自動試験は許可 今回はコード開発優先

## 段階

- [x] 計画
- [x] 実装
- [ ] テスト
- [x] レビュー
- [ ] バージョン更新（対象外：追加コマンドのみ）
- [ ] 統合確認（完成まで延期：オーナー指示）
- [ ] 届ける
- [ ] 動作確認

## 作業・検証の結果

- `scripts/project_knowledge_context.py`：明示指定 DB を read-only で開き project 知識と出所参照を出力
- `scripts/project_knowledge_session.py`：同じ project 知識を Codex / Claude Code の初回プロンプトへ貼り付ける形式で出力 自動起動・自動注入は行わない
- 独立レビュー `ctx_33df8c58f732`：BLOCKER 0件・MAJOR 0件 時間経過での自動期限切れは確定仕様ではないため初回指摘を撤回
- 確認：`py_compile` と `--help` は実装担当が成功を報告 DB 動作は未検証
- 独立再レビュー `ctx_1314995587de`：前回重大指摘を解消 出所参照そのものの存在・内容は独立検証しないと明示
- 未完：Mock DB での機能確認 実セッションへの自動接続 根拠そのものの検証
- 完成まで統合テストを実行しない 実会話・実 DB の自動読取は行っていない

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-24 | 新規 → IN_PROGRESS | Manager | project 知識の読出しコードを実装し独立レビュー Mock 動作確認は未実施 |
| 2026-11-24 | IN_PROGRESS → 取り下げ | Manager | 残りを 043 へ統合 実装は継続して使用 |
