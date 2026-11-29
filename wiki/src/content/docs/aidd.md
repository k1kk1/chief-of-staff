---
title: AIDD の活用
description: AIDD のスキルの使い所と cos との分担
---

**AIDD は要件定義から改善サイクルまでの工程を各スキルが担い 台帳を動かすのは親 Manager だけ cos は依頼と照合を受け持つ**

- 原本：`~/src/agent-skills/<name>/SKILL.md`
- 本ページは各スキルの使い所の要約

## 工程とスキル

```mermaid
flowchart LR
  F[aidd-flow<br>工程の判定] --> R[aidd-req<br>要件定義]
  R --> H[aidd-hld<br>基本設計]
  H --> S[aidd-setup<br>導入]
  S --> D[aidd-dev<br>改善サイクル]
  D --> D
  B[work-brief<br>4要素] -.-> D
```

| スキル | 使い所 | 呼び方の例 |
| --- | --- | --- |
| `aidd-flow` | 状態から次の工程を判定し 足りない工程から改善サイクルの完了報告まで進める | 「AIDDで進めて」「今の状態から続けて」 |
| `aidd-req` | エージェントへ渡す要件定義書（タスク仕様）を13節の固定テンプレートで作る | 「要件定義書を作って」 |
| `aidd-hld` | AI を組み込むシステムの基本設計書を13節で作る（決定的コードと LLM の判断の分離線など後から変えると高くつく境界だけ） | 「基本設計書を作って」 |
| `aidd-setup` | AIDD（Manager と4役）を導入し 起動確認・現状把握・最初の計画を台帳へ書き出す | 「AIDDを導入して」 |
| `aidd-dev` | Manager がチケットを切り出して4役へ並列に委任し 毎サイクル動く成果物を届ける | 「進めて」「成果物を届けて」 |
| `work-brief` | 着手前に Goal・Context・Constraints・Done when を整理し 完了時に照合する | 「4要素を整理して」 |

## aidd-dev の4役

- `aidd_dev_mid`：通常の実装と既存コードへの統合
- `aidd_dev_junior`：局所的な実装・テスト・小規模修正
- `aidd_designer`：専門的な UI・UX・ビジュアル設計だけ（高価なモデル）
- `aidd_reviewer`：実装者と別のレビュー（修正は最大2周）

## cos との分担

```mermaid
flowchart LR
  U[オーナー] --> O[COS Orchestrator]
  O -->|AIDD の開発を依頼| M[親 Manager<br>台帳 .aidd/README.md]
  M --> R4[4役]
  O -->|単発の作業| W[Worker]
```

| 担当 | すること |
| --- | --- |
| 親 Manager | 台帳とチケットを動かす・4役へ委任・統合・完了報告 |
| COS Orchestrator | 依頼の整理と引き渡し・返却の照合 Manager の代わりはせず監視しない |
| COS Memory | 両者の会話を蓄積し 知識と過去の調査を渡す |

- 台帳を動かすのは親 Manager だけ（同時に1セッション）
- プロバイダーは固定しない（Claude Code・Codex・Pi・Hermes から選ぶ）
- 例（オーナー 今）：Pi の親 Manager を `.aidd/scripts/pi-manager.sh` で起動
- 例（オーナー 今）：オーケストレーターの開発・文書は COS-xxx チケットでワーカーへ直接委任
- 詳しく：[開発スタイル](dev-style.md)
