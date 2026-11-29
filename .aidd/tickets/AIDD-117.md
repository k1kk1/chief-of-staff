# AIDD-117：すべての操作をcosコマンドで実行する

- Status：DONE / Type：feature / 重さ：normal
- 依存：実装中のAIDD-111完了後に着手。AIDD-114・118より先に実施し、同一ファイルを同時編集しない。
- 目的：公開コマンドを `cos` に統一し、`cos-memory` 実行入口を廃止する。
- 受け入れ条件：
  1. `cos` 経由で既存Memoryコマンドと `cos chat sync` が動き、CLI・ヘルプ・利用者向け文書とpyprojectの公開入口が `cos` に統一される。
  2. hook・launchdが生成するコマンドはインストールされた `cos` を使い、合成設定とMockで引数・終了コードを確認する。
  3. 一時HOMEで既存設定を保持し、対象テストと既存利用シナリオの合成テストが成功する。
- 制約：この端末の実際のhook・launchdの登録変更、本番DB・実ログ・実モデル・ネットワークは禁止。実登録の切替はCOSオーケストレーターが別途オーナー承認後に実施。旧 `cos-memory` の廃止は明示的な互換性変更として文書化する。
- 結果：cosのみの入口、hook/launchd生成と文書を変更。独立再レビュー重大指摘0件、mainで全1091件成功。実インストール・実登録切替は未検証。
- 承認：2026-11-29 オーナー指示をCOSオーケストレーター経由で受領。

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-29 | 起票 → BACKLOG | Manager | AIDD-111と所有ファイルが重なるため完了待ち |
| 2026-11-29 | BACKLOG → READY | Manager | AIDD-111をmainへ統合 |
| 2026-11-29 | READY → IN_PROGRESS | Manager | 子worktreeで実装開始 |
| 2026-11-29 | IN_PROGRESS → IN_REVIEW → DONE | Manager | 再レビュー重大指摘0件、main全1091件成功 |
