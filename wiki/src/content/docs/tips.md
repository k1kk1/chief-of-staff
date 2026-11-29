---
title: Tips
description: 依頼の書き方・好みの設定・記憶のたどり方・費用・困ったとき
---

**依頼は4要素で書き 好みは `AGENTS.local.md` に置き 記憶は推測の前に原文まで開く**

## 依頼の書き方（4要素）

```mermaid
flowchart LR
  G[Goal<br>実現する結果] --> C[Context<br>判断に要る現状]
  C --> K[Constraints<br>変更範囲・守ること]
  K --> D[Done when<br>確認できる完了条件]
```

- Goal：作業で実現する結果と対象
- Context：現在の状態・原資料・背景のうち判断に必要なもの
- Constraints：変更範囲・保持対象・守る制約
- Done when：コマンドの結果や成果物で確かめられる条件
- 「適切」「きれい」だけで完了を決めない
- 埋められない要素は質問として分ける

例

```text
Goal: 説明ページのインストール条件を更新
Context: 既存ページと install.sh に現在の条件がある
Constraints: 文書だけ コードは変更しない
Done when: ページの条件が install.sh と一致し リンク切れが 0
```

## 返答と質問の形式を自分好みにする

**`~/.cos/AGENTS.local.md`（追跡外）に書くと 共通ルールより先に読まれる**

例（オーナーの設定 要約）

```markdown
# 追加ルール（この端末のオーナー用 追跡外）

- 返答は「届けたもの・やったこと・あなたに求めること・次の一手」の4見出し
- やったことは最大5行 全体の目安は30行
- 「あなたに求めること」は連番を振り 各項目に「課題：」「提案：」を1行ずつ
- 起動したほかのセッションの表示名も先頭に役割を入れる（例 `Worker | …`）
```

- 共通ルール `~/.cos/AGENTS.md` には個人の好みを書かない
- 委任のスタイル：`~/.cos/local/styles/<名前>.md`（`cos delegate --style <名前>` で渡す 今）

## 記憶のたどり方

- 推測の前に いちばん新しい言及を探し 原文まで開いてから使う
- 今：`cos ct search` → `cos ct expand` で元の発言へ
- 予定：view で探す → `memory_zoom` で原文 → 無ければ `memory_search`・`memory_logs` で他のセッション
- 起動時の入口に「確認不能」とあれば 会話木の内容で現在を断定しない

## 費用の上限

- 実行役はサブスクリプション内だけ（Pi・Codex・Claude Code・Apple FM） 従量課金は使わない
- learn の日次上限：`daily_token_budget`（既定 200,000 トークン）
- 予定：要約の日次上限 200,000 トークン（learn とは別枠）
- 上限に達すると止まり 翌日に続きから再開

## タブ名

- オーケストレーター：`COS Orchestrator | 全体`・`COS Orchestrator | <slug>`（`cos start` が付ける 変えない）
- 会話の記録と二重起動の判定にタブ名を使用
- ほかのセッションの例（オーナー）：`Pi Manager N | …`・`Worker | …`
- 開き直したときの古いタブ：[連携](integrations.md#今の-orca-での動き)

## 困ったとき

| 症状 | 確認 |
| --- | --- |
| `cos` が起動しない | `cos status` の「足りないもの」 |
| 端末でない場所で止まる | `cos setup --register` で質問なしに設定 |
| 既定のエージェントが無い | `cos setup` か `--agent <ID>` |
| 取り込まれない | 許可プロジェクトの登録（`cos setup --register`）と `cos status --ingest` |
| 誤った知識が出る | `cos knowledge revoke <id> --reason "理由"` |
| 学習が止まった | 日次上限 翌日に再開 `cos schedule status` |
| Orca の一覧が取れない | 起動しない 重複を承知なら `cos start --new` |

ほかの疑問：[用語集・FAQ](glossary.md#faq)
