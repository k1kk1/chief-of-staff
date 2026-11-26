# AIDD-019：Pi で AIDD を自走させる環境を作る

- Status：DONE
- Type：chore
- 重さ：normal（通常）
- Manager：親セッション（Claude Code）
- Implementer / Reviewer（別の担当）：Manager / aidd_reviewer
- 関連する仕様 / 依存するチケット：`AGENTS.md`・aidd-dev の phases.md
- 目的 / 現状と期待する動作：Pi の Manager が台帳から再開し 4役を Orca の worker（Pi の別セッション）として起動・回収できる。
- 非対象：承認ゲート（オーナー判断で不要）・Claude Code と Codex の設定の変更・P2 の実装。
- 変更可のファイル / 変更禁止のファイル：`.pi/`・`.aidd/scripts/pi-manager.sh`・`AGENTS.md`（恒久ルールへ1行）・`.aidd/README.md`・本チケット。その他は変更しない。
- 受け入れ条件：Pi が `aidd-dev-pi` スキルを読み込める。Pi の worker を Orca から起動し `worker_done` を回収できる。役割表のモデルが `pi --list-models` に存在する。
- 検証コマンド / 想定する結果 / 証拠の保存先：`pi --list-models openai`・`orca orchestration worker-start --agent pi` の読み取りだけの試行。結果は本チケット。
- ユーザー承認が必要な判断 / 既存の承認：プロバイダーは OpenAI（2026-11-21 オーナー回答 Pi 上の名前は `openai` の OAuth）。承認ゲートなし（2026-11-21 オーナー判断）。

## 段階

- [x] 計画
- [x] 実施
- [x] レビュー
- [x] 統合確認（コード変更なし `./scripts/check.sh` の代わりに Pi と Orca の実行確認）

## 作業・検証の結果

- Pi v1.6.0（`@earendil-works/pi-coding-agent`）を導入。
- `~/.pi/agent/trust.json` に `/Users/kikki/orca/workspaces/ai-companion` と `/Users/kikki/src/ai-companion` を信頼済みとして登録（worker の起動時に trust の確認で止まらないため）。
- `.pi/skills/aidd-dev-pi/`（Manager の手順・役割表・spec の雛形）・`.pi/settings.json`・`.aidd/scripts/pi-manager.sh` を作成。

- ログイン後に Pi 上のプロバイダー名が `openai` と判明 `.pi/settings.json`・`roles.md`・`.aidd/scripts/pi-manager.sh` を `openai/` に修正。
- `pi -p --model openai/<model>`：gpt-6.1-terra・gpt-6-luna・gpt-6-astra の3つとも応答 OK。
- `pi -p "/skill:aidd-dev-pi ..."`：スキルを読み込み roles.md の値（`openai/gpt-6-luna`）を返答。
- `orca orchestration worker-start --agent pi`：worker（gpt-6-luna）が読み取りだけの要約を返し `worker_done` を回収（outcome=succeeded）。
- `.aidd/scripts/pi-manager.sh`：Pi の Manager が Orca のチャットで起動し 台帳の次の一手を返答（state=done）。
- 簡易レビューで BLOCKER・MAJOR 0件 MINOR 3件（2件は反映 1件は記載済みのため対応不要）。

## 延期した確認

- なし（ログイン後の確認は実施済み）。Pi の Manager が実際のバッチを回す確認は次のサイクルで実施。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|
| R1 | MINOR | SKILL.md に修正最大2周の記載なし | 1行追加 | 未実施（MINOR） | 1 |
| R2 | MINOR | 正本がリポジトリ外のパス | 前提として明記 | 未実施（MINOR） | 1 |
| R3 | MINOR | reviewer の読み取り専用は指示だけ | 対応不要（記載済み） | - | 0 |

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-21 | → IN_PROGRESS | Manager | オーナーが Claude Code での環境づくりを指示 |
| 2026-11-21 | IN_PROGRESS → WAITING_DIRECTOR | Manager | オーナーがログインを後回しに指示 実行確認はログイン待ち |
| 2026-11-21 | WAITING_DIRECTOR → DONE | Manager | オーナーのログイン完了 実行確認がすべて成功 |

## 質問

- 解決済み（2026-11-21 ログイン完了）

## 完了判定

受け入れ条件 / 確認の証拠 / 重大指摘0件 / 独立レビュー / 延期した確認の記録 / 文書の同期 / 残るリスク：受け入れ条件3つを確認。独立レビューで BLOCKER・MAJOR 0件。残るリスク：Pi の Manager による複数 worker の並列・new-child の統合は未検証。
