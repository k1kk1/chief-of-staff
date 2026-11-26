# AIDD-027：P2用LLM提供元・予算・データ送信条件の決定

- Status：DONE
- 統合メモ（2026-11-21）：別セッションの評価ブランチでは AIDD-018。AIDD-015 の OD-04（BACKLOG の判断待ち）と同じ論点。本チケットを OD-04 の質問の置き場所とする
- Type：research
- 重さ：normal
- Manager：親セッション
- Implementer / Reviewer（別の担当）：未割当 / 別担当
- 関連する仕様 / 依存するチケット：詳細設計 OD-04、AIDD-022・025・026
- 目的 / 現状と期待する動作：詳細設計はProviderをnone/fakeに留め、提供元と予算を未決としている。実LLM接続および第三者ペルソナAIによる外部評価に先立ち、送信データ・提供先・費用上限を決める。
- 非対象：無承認のProvider接続、秘密を含む実ログ送信、提供元決定前の課金。
- 変更可のファイル / 変更禁止のファイル：変更可：本チケット、回答後にManagerが指定する設計資料 / 変更禁止：回答前のProvider実装・外部API呼出
- 受け入れ条件：
  - Provider/モデル、評価用ペルソナの提供元、送信対象と秘匿化条件、保存・保持条件を決定する。
  - 日次/累計の費用上限、停止条件、価格変動時の扱い、トークン計測方法を決定する。
  - 決定内容をOD-04・該当する安全境界へ同期し、実Provider接続と実評価を別チケットで実施可能にする。
- 検証コマンド / 想定する結果 / 証拠の保存先：判断記録と関連文書の同期確認 / 本チケットに回答を記録。
- ユーザー承認が必要な判断 / 既存の承認：必要（外部サービス・送信内容・費用の選択）。

## 段階

- [x] 調査
- [x] 報告
- [x] 判断

## 作業・検証の結果

未着手。

## 延期した確認

外部サービスの実接続・課金・実データ送信は回答後の別チケットまで延期。

## 独立レビューと修正の履歴

| 指摘ID | 重要度 | 根拠・再現 | 対応 | 再レビューの結果 | 同じ原因の修正回数 |
|---|---|---|---|---|---|

## 質問

- 質問：P2実装と第三者ペルソナ評価に使用するLLM提供元・モデル、送信してよい匿名/合成データの範囲、日次および累計の費用上限を指定してください。
- 背景：OD-04が未決です。自動知識処理と第三者評価のために外部APIを使う場合、データ送信と課金が発生します。決定前はfake/local stubのみで進行します。
- 選択肢案：1) 合成・匿名データのみを指定Providerへ送信し、費用上限を設定（推奨） 2) 実Providerは使わずローカル評価に限定 3) Provider・データ範囲・上限を個別指定
- 回答：2026-11-24 オーナー「サブスク内で良いです」「再利用側の安全リスクは考えないこととする」
  - 提供元とモデル：Pi の `openai` OAuth と `gpt-6-luna`（サブスクリプション内だけ 従量課金なし 以下の提案・改訂案の API キーと Sonnet は不採用）
  - データ：このプロジェクトの Codex・Claude Code 会話の digest（Claude Code は 2026-11-24 オーナー「claudeも許可して良いよ」）
  - 費用：追加の API 課金0 日次200,000トークンで停止
  - 保持：契約プランの条件に従う
  - 保留：評価ペルソナと採点者（評価を再開する時に判断）

### 提案（2026-11-24 オーナー指示で作成 未承認）

| 項目 | 提案 |
|---|---|
| 提供元 | Anthropic Claude API（直接契約 Messages API だけを使用） |
| モデル | judge：`claude-haiku-5-5` review：`claude-sonnet-5-5` merge：`claude-opus-5-5` |
| 評価ペルソナ | 同じ提供元の `claude-sonnet-5-5` |
| 送信データ | 合成データだけ 許可リスト方式 送信直前に再秘匿化 |
| 送信禁止 | 実会話・実 DB・実ログと その匿名化版 |
| 製品の費用上限 | 日次1 USD 累計10 USD |
| 評価の費用上限 | 1回2 USD 累計10 USD |
| トークン上限 | 日次200,000（既存値を維持 費用上限と先に達した方で停止） |
| 停止条件 | 上限到達・認証失敗・usage 欠落・価格不明のモデル・許可外データで即時停止 自動再開なし |
| 価格変動 | 単価表を版と日付付きで設定に固定 単価変更時は更新まで停止 |
| 計測 | 応答の usage の実測値 送信前の見積もりは文字数÷3 |
| 資格情報 | 専用 API キーを環境変数で渡す 保存・ログ出力なし |

- 選択肢1との差：匿名データを除外 匿名化の漏れは送信後に取り消せず AIDD-036 の実会話の禁止とも整合
- 使わない機能：Batch（29日保持）・Files・Managed Agents・Fable 系（30日保持が必須）
- 範囲の拡大：合成データの評価結果を添えて別途承認を求める

費用の試算（公式単価 2026-11-24 確認 件数・出力量は仮定で未測定）

| 用途 | 単価 入力/出力（USD/100万トークン） | 1件の仮定 入力/出力 | 1件 | 1日の件数 | 1日 |
|---|---|---|---|---|---|
| judge | 0.10 / 0.50 | 1,500 / 500 | 0.0004 | 20 | 0.008 |
| review | 2 / 10 | 4,000 / 2,000 | 0.028 | 10 | 0.280 |
| merge | 4 / 20 | 12,000 / 3,000 | 0.108 | 1 | 0.108 |

- 合計：1日 0.396 USD 115,000トークン 30日で約12 USD（常用時 累計10 USD は約25日で到達）
- review を `claude-opus-5-5` にした場合：1日 0.676 USD 30日で約20 USD

比較した案

- OpenAI API：`gpt-6.2-sol` 2 / 10、`gpt-6-luna` 0.10 / 0.50（Haiku 5.5 と同額） 保持は監視ログ最大30日 詳細は「改訂案」
- 訂正（2026-11-24）：初版は `gpt-6-luna` を見落とし `gpt-5.4-nano` と比較 「judge は Haiku が安価」を撤回
- ローカル限定（Apple Foundation Models）：合成の生成は AIDD-038 で実証 課金・OS サービスの通信は未検証 上限到達時の代替候補
- Claude Code・Codex のサブスクリプション経由：利用条件と費用計測を未確認のため不採用

データの扱い（公式資料 2026-11-24 確認）

- 学習：明示の許可なしに使用しない
- 保持：公式資料間で記述が異なる「既定で会話内容を保持しない」と「30日以内に削除」安全側の最大30日で計画
- 例外：安全系の検知時は最大2年 法令上の保持あり
- 出典：<https://platform.claude.com/docs/en/about-claude/pricing> <https://platform.claude.com/docs/en/manage-claude/api-and-data-retention> <https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data> <https://developers.openai.com/api/docs/pricing> <https://developers.openai.com/api/docs/guides/your-data>

### 改訂案（2026-11-24 オーナーの検討依頼 未承認）

**軽量モデルとスキル形式のルールで動かし Pi 経由の `gpt-6-luna` を第一候補にする**

| 項目 | 改訂案 |
|---|---|
| judge・review | `gpt-6-luna`（Pi の非対話起動） |
| merge・Skill 候補の再レビュー | `claude-sonnet-5-5`（API キー） |
| ルール | judge / review / merge ごとに SKILL.md 形式で管理 本文を `--system-prompt` で必ず渡す |
| 認証 | API キー（ChatGPT の OAuth は合成データの試行に限る） |
| 実行 | 1ジョブ1プロセス ツールなし セッション保存なし 自動再試行なし |

- コード側の担当：JSON 契約・文字数・根拠 ID・scope・再秘匿化・予算（モデルへ委ねない）
- 起動の候補：`pi -p --mode json --no-session --no-tools --no-mcp --no-extensions --no-skills --no-context-files --no-approve --offline --system-prompt <file> --model openai/gpt-6-luna --thinking low`
- 試算（件数の仮定は同じ）：全て luna は1日0.025 USD（30日0.74） merge だけ Sonnet は1日0.076 USD（30日2.28）
- 設計の変更：Pi は新しい外部実行依存 詳細設計 §2 の `urllib.request` と異なるため採用時に改訂
- 未検証：luna の日本語での判定品質・上記引数の組合せ・API キーと OAuth の優先順・出力上限の強制
- 出典：Pi 1.6.0 同梱の `docs/cli.md`・`docs/skills.md`・`docs/security.md`・`docs/settings.md` <https://developers.openai.com/api/docs/pricing.md> <https://developers.openai.com/codex/noninteractive.md> <https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan> <https://code.claude.com/docs/en/legal-and-compliance>

回答してほしい項目

- Q1 提供元とモデルは提案のとおりでよいか
- Q2 送信は合成データだけでよいか
- Q3 費用上限は提案のとおりでよいか

## 状態の履歴

| 日時 | 遷移 | 担当 | 根拠 |
|---|---|---|---|
| 2026-11-21 | 起票 → WAITING_DIRECTOR | Manager | OD-04、外部送信と課金条件の判断が必要 |
| 2026-11-24 | WAITING_DIRECTOR 継続 | Manager | オーナー指示で提案を記載 回答待ち |
| 2026-11-24 | WAITING_DIRECTOR 継続 | Manager | 軽量モデルと Pi の改訂案を追記 luna の比較を訂正 |
| 2026-11-24 | WAITING_DIRECTOR → DONE | Manager | オーナー回答を記録 評価分は評価を再開する時に判断 |

## 完了判定

選択されたProvider・データ境界・予算上限を記録し、OD-04へ同期。回答まで実Provider接続なし。
