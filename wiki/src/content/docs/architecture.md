---
title: 仕組み
description: 3層・記憶・オーケストレーター・コマンド一覧
---

**cos は「機能・パック・カスタム」の3層 記憶は全セッションの会話を木にして蓄積し オーケストレーターは共通ルールで委任する**

- 「今」：2026-11-29 時点で動く内容
- 「予定」：COS Memory v2（`docs/orchestrator/memory-v2.md`）と COS-015（範囲と拡張パック）の内容

## 3層

**別の道具でも要るものは機能 特定の道具が無いと意味がないものはパック 好みはカスタム**

```mermaid
flowchart TB
  subgraph C[カスタム 追跡外]
    C1[AGENTS.local.md]
    C2[local/ styles・skills]
    C3[config.toml の値]
  end
  subgraph P[拡張パック]
    P1[Orca パック 同梱]
    P2[herdr パック 同梱]
    P3[利用者の拡張 保証外]
  end
  subgraph F[cos の機能]
    F1[記憶]
    F2[委任の約束]
    F3[登録・設定・状態]
  end
  C --> P --> F
```

今

- 機能とパックの区別はなく Orca・herdr の処理はコアのコードに直書き
- カスタムの置き場所（`~/.cos/AGENTS.local.md`・`~/.cos/local/`・`~/.cos/config.toml`）は使用中

予定（COS-015）

- パックを `~/.cos/hosts/<名前>/` に分離
- 読む順：共通ルール → パックの起動ルール → `AGENTS.local.md`
- Orca・herdr は本体が保守する同梱パック 範囲外のツール・エージェントは同じ形の拡張（ベストエフォート COS-017）
- サポート範囲：[連携](integrations.md#サポート範囲)
- 詳細：[連携](integrations.md)

## 記憶の流れ

```mermaid
flowchart LR
  L[原ログ<br>Pi / Claude Code / Codex] -->|読み取り専用| I[取り込み]
  I --> R[秘匿化]
  R --> T[セッションごとの二分木]
  T --> V[view<br>古いほど粗い]
  V -->|畳むときだけ| S[要約]
  T --> K[知識化 learn]
  K --> D[(DB)]
  T --> D
```

**取り込み**

- 原ログを読み取り専用で読む
- 今：Codex・Claude Code の会話を知識用に取り込み（`cos ingest`・`cos run`）
- 今（実装済み 実ログ未検証）：`cos chat sync` が Pi・Claude Code・Codex のセッションごとに取り込み
- 予定：全エージェント種の全セッションを1つの記憶に蓄積

**秘匿化の7種**

- 秘密鍵の PEM ブロック
- `Authorization:` ヘッダの値
- 既知の形式のトークン（`sk-`・`ghp_`・`github_pat_`・`xox?-`・`AKIA` など）
- JWT
- URL に埋め込まれた資格情報
- `api_key`・`secret`・`token`・`password` などに続く代入値
- メールアドレス

置換は `[REDACTED:<種類>:<HMAC の先頭8文字>]` 元へは戻せない

**セッションごとの二分木と view**

- 葉：発言1件 512B 以内の発言は原文
- 親：隣り合う2つをまとめた1行（512B 以内）
- view：ログ全体を欠落・重複なく覆う行の列 古いほど粗い
- 今（実装済み 実DB未検証）：`cos chat view` で予算内の view を表示
- 今の運用：会話木 v0.x（`cos ct`）がオーケストレーターの会話だけを木にし `index.md` を起動の指示へ貼る
- 予定：`index.md` を廃止し view を毎ターンの入口で渡す（Pi は入力の差し替え Claude Code・Codex は hook）

**畳むときだけの要約**

- view が予算を超えたときだけ 兄弟2行を親1行へ畳んで要約
- 親を前もって作らない
- 要約の日次上限：200,000 トークン（learn とは別枠）
- 上限に達したら未要約の暫定行で描き 翌日に再開

**知識化**

- 今：会話の digest から知識を作り 公開（`cos learn`）
- 予定：digest を廃止し learn は木の枝を 4,000 字で描いた入力を使う 知識の出どころは木の位置

**DB**

- 今：`~/.cos-memory/companion.sqlite3`
- 予定：`~/.cos/cos.sqlite3` 1つ（知識・木・本文） 秘匿化した本文は別の表に保存

## オーケストレーター

```mermaid
flowchart LR
  A[依頼] --> B[4要素に整理]
  B --> C{範囲内か}
  C -->|範囲外| Q[オーナーに確認]
  C -->|範囲内| D[作業エージェントへ委任]
  Q --> D
  D --> E[返却]
  E --> F[Done when と照合]
  F --> G[報告]
```

共通ルール（`~/.cos/AGENTS.md`）

- 着手前に対象・成果・変更範囲・完了条件を確認
- 委任では Goal・Context・Constraints・Done when を渡す
- 返却を各 Done when に照らし 未検証は未検証と報告
- 不可逆な操作はオーナーの承認
- 端末ごとの `AGENTS.local.md` があれば最初に読む

範囲

- 全体用（`COS Orchestrator | 全体`）：制限なし
- プロジェクト用（`COS Orchestrator | <slug>`）：登録したルート・その worktree・そのプロジェクトの Task Workspace
- 範囲外への書き込み・委任・コマンド実行の前に確認 読むだけは確認しない

委任の約束

- 依頼文の4要素
- 返却の照合
- 今：`cos delegate`・`cos collect`・`cos verify` も利用可能
- 予定（COS-015）：上の3つを廃止し ルールと task-brief スキルで委任 返却は作業フォルダの `returns/` のファイル

## コマンド一覧

今

| 区分 | コマンド |
| --- | --- |
| 起動・設定・状態 | `cos`・`cos start`・`cos restart`・`cos setup`・`cos status` |
| 委任 | `cos delegate`・`cos collect`・`cos verify` |
| 記憶 | `cos ingest`・`cos run`・`cos learn`・`cos knowledge`・`cos backup`・`cos replay`・`cos init` |
| 記憶 v2（実装済み 実運用前） | `cos chat sync`・`cos chat view`・`cos chat mcp` |
| 会話木 v0.x | `cos ct` |
| 入口と定期実行 | `cos hook`・`cos schedule`・`cos skills`・`cos launch` |
| その他 | `cos project`・`cos discover`・`cos hint`・`cos triage`・`cos judge-reject` |

予定（COS-015 2026-11-29 オーナー承認）

- 残す基準：エージェントの外で決まった処理をするものだけ
- 廃止：`delegate`・`collect`・`verify`・`launch`・`hint`
- `cos start`：Orca パックの近道として残す
- `cos ct`・`cos triage`：会話木 v0.x と digest の廃止に合わせて整理
