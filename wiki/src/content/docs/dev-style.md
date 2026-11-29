---
title: 開発スタイル
description: オーケストレーター・マネージャー・ワーカーの役割分担
---

**オーケストレーターは引き渡しと照合 台帳と委任はマネージャー 作業はワーカーが1チケット1子ワークスペースで行う**

- 本ページはオーナーの開発スタイルの例
- cos 自体の開発（このリポジトリ）で使用中

## 役割分担

```mermaid
flowchart TB
  U[オーナー<br>方針と不可逆な操作を承認] --> O[COS Orchestrator<br>依頼の整理・引き渡し・照合]
  O -->|AIDD の開発| M[Manager<br>台帳・委任・統合]
  O -->|単発の作業| W1[Worker]
  M --> W2[4役のサブエージェント]
```

| 役割 | 担当 | しないこと |
| --- | --- | --- |
| オーナー | 方針の決定・不可逆な操作の承認 | — |
| オーケストレーター | 依頼の整理・引き渡し・返却の照合・報告 | Manager の代わり・Manager の監視 |
| Manager（親セッション） | 台帳 `.aidd/README.md` を動かす・切り出し・委任・統合 | タスク本文の読み込み |
| Worker | 依頼された1チケットの作業と返却 | 台帳の編集・範囲外の変更 |

- オーケストレーターが Manager の状況を読むのは 聞かれたときだけ
- AIDD の台帳を動かす Manager は同時に1セッション

## ワーカーは1チケット1子ワークスペース

- チケットごとに子ワークスペース（worktree とブランチ）を作る
- ワーカーはそのブランチでコミットし main への統合と push はしない
- 統合はオーケストレーターまたは Manager が行う
- 所有ファイルが重ならなければ並列（同時起動は3つまで）

## 依頼文の4要素と返却の照合

```mermaid
sequenceDiagram
  participant O as オーケストレーター
  participant W as Worker
  O->>W: Goal・Context・Constraints・Done when
  W->>W: 作業とコミット
  W-->>O: 結論・完了条件ごとの結果・未検証
  O->>O: Done when と1件ずつ照合
```

- 返却は1行1項目（結論・完了した条件・ブランチとコミット・未検証）
- 未実施の検証は「未検証」と明記
- 通知が届いただけでは完了扱いにしない
- 書き方：[Tips](tips.md#依頼の書き方4要素)

## オーナーの承認が要る操作

- 外部公開
- 本番デプロイ
- 課金
- データ消去
- 破壊的な Git 操作
- 秘密情報の外部送信
- 担当範囲の外への書き込み・委任・コマンド実行（プロジェクト用オーケストレーター 読むだけは不要）

## チケットの種類

| 種類 | 管理 | 置き場所 | 例 |
| --- | --- | --- | --- |
| COS-xxx | オーナーと COS オーケストレーター | `.aidd/tickets/COS-xxx.md` | オーケストレーターの開発・仕様書・本 wiki（COS-016） |
| AIDD-xxx | AIDD の Manager | `.aidd/tickets/AIDD-xxx.md`（台帳 `.aidd/README.md`） | COS Memory の実装 |

- COS-xxx は AIDD の台帳とは別
- 台帳の流れ：`BACKLOG → READY → IN_PROGRESS → IN_REVIEW → DONE`
- AIDD の使い方：[AIDD の活用](aidd.md)
