---
title: 使い方
description: 毎日の流れ・cos status・記憶の読み出し・知識・自動学習
---

**毎日はオーケストレーターに頼むだけ 状態は `cos status` 記憶は道具とコマンドで読み出す**

## 毎日の流れ

```mermaid
sequenceDiagram
  participant U as 利用者
  participant O as オーケストレーター
  participant W as 作業エージェント
  participant M as COS Memory
  U->>O: cos で開いて依頼
  O->>W: 4要素の依頼文で委任
  W-->>O: 返却
  O->>U: 照合して報告
  Note over M: 毎朝 会話を取り込み 知識を作る
  M-->>O: 次の起動で知識・会話を渡す
```

1. プロジェクトのフォルダで `cos`（全体用は `cos start --global`）
2. チャットに依頼を書く
3. 報告を読み 求められた判断に答える
4. 翌朝の自動学習で 会話が知識になる（設定した場合）

- 同じタブ名のセッションが開いていれば 新しく起動せず そのセッションへ案内

## cos status

```sh
cos status
```

**設定と状態を1画面に表示 読み取りだけ**

- 機能ごとの LLM：オーケストレーター・委任・学習・会話木の要約と設定元
- プロジェクトとオーケストレーター：全体用と登録済みプロジェクトのセッションの有無
- 毎朝の定期実行：登録・前回の learn・前回の自動実行
- 足りないもの：「なし」なら設定は完了

- 取込の状況：`cos status --ingest`

## 過去の調査の読み出し

今

- 起動時：会話木の入口（`index.md`）がオーケストレーターの最初の指示に入る
- 検索：`cos ct search <語>`・`cos ct ask <問い>`
- 枝を開く：`cos ct expand`
- 知識から出所へ：`cos ct origin`
- 今（実装済み 実MCP未検証）：MCP サーバー `cos chat mcp` の道具 `memory_*`

予定（COS Memory v2）

- たどるのは MCP の道具だけ（md・grep は使わない）
- `memory_view`：その会話の view
- `memory_zoom`：行を子2行へ 葉なら発言の全文
- `memory_search`：全文検索
- `memory_logs`：範囲内のセッションの一覧
- `memory_date`：発言の日時
- `memory_origin`：知識の出所

## 知識の確認と取り消し

```sh
cos knowledge list                          # 公開中の知識と id
cos knowledge search <語>                   # 語で検索
cos knowledge history <id>                  # 版と操作履歴
cos knowledge revoke <id> --reason "理由"   # 取り消し
cos knowledge add "文" --project <ID>       # 手動で追加（300文字まで）
```

- 公開された知識は既定で残す
- 取り消しは利用者が決めたときだけ
- 例（オーナー）：エージェントの判断だけでは取り消さない
- 取り消した知識は次の起動に含まれず 次の learn で再提案しない

## 毎朝の自動学習

```sh
cos schedule install --hour 7 --minute 0 --limit 30   # 毎朝 7:00 に30件まで
cos schedule status                                   # 登録と前回の結果
cos schedule uninstall                                # 自分の登録だけを外す
```

- 中身：DB の控え → learn
- 許可プロジェクトの会話の要約を 確認なしに実行役（サブスクリプション内の Pi・Codex・Claude Code・Apple FM）へ送る
- 1日のトークン上限（`daily_token_budget`）で止まり 翌日に続きから再開
- 手動：`cos learn --limit 5`

知識を起動時に渡す

- 今：`cos hook install claude`（Claude Code の SessionStart で知識を渡す）
- 予定：Codex・普段のセッションにも hook で記憶を渡す（AIDD-114・118）
