---
name: aidd-dev-pi
description: Pi で AIDD の改善サイクルを回す Manager 用スキル — 4役を Orca の worker（Pi の別セッション）として起動し 返却を受けて統合・届けるまでを進める 「再開」「進めて」「続きを進めて」「細かい修正をまとめて直して」などで使用
---

# AIDD 改善サイクル（Pi 版）

**手順は aidd-dev と同じ 違いは委任の方法だけ（サブエージェントの代わりに Orca の worker を起動）**

正とする文書

- 運用のルール：`AGENTS.md`
- 前提：開発機に aidd-dev スキル（`~/.claude/skills/aidd-dev/`）が入っている
- 手順：`~/.claude/skills/aidd-dev/references/phases.md`（0 再開プロトコル・1 改善サイクル・2 重い確認）
- チケットの形式と鮮度ルール：`~/.claude/skills/aidd-dev/references/ticket-format.md`
- 役割とモデル：[roles.md](roles.md)
- worker への指示の雛形：[worker-spec.md](worker-spec.md)

phases.md の読み替え

- 「サブエージェントの起動」：Orca の worker の起動（下記の「委任」）
- 「役割が見つからない場合の代替起動」：使わない（役割は spec で指定するため）
- 「子エージェントが実行許可待ちで停止」：Pi に承認の確認はないため発生しない
- 「サブエージェントの返却」：worker の `worker_done`

## 委任

**Orca のガイドを1回読んでから起動する**

Manager は起動経路にかかわらず、この `SKILL.md` を必ず読み込んでから再開する。推奨入口 `.aidd/scripts/pi-manager.sh` は `orca agent launch --agent pi` の prompt に `/skill:aidd-dev-pi` を付ける。別の起動経路でも `/skill:aidd-dev-pi` を明示するか、起動後にこのファイルを読む。

1. `orca skills get orchestration` を実行して手順を読む（1セッション1回）
2. [worker-spec.md](worker-spec.md) の雛形で spec を作り `--spec-file` で渡す（雛形の「返却」の2行は書き換えずにそのまま入れる）
3. worker を起動する

```sh
orca orchestration worker-start --agent pi \
  --model <roles.md のモデル> --effort <roles.md の effort> \
  --worktree <下記> --task-title "AIDD-0xx <役割>" \
  --display-name "Worker | AIDD-0xx <役割>" --spec-file <spec のパス> --json
```

4. 起動したらターンを終える（Orca が返却で起こす ポーリングは禁止）

追加の指示（`orca orchestration send` で同じ worker に作業を渡す場合）にも 雛形の「返却」の2行をそのまま付ける

作業場所（防護柵2：書き込み担当は1人）

- 書き込む worker が1人：`--worktree current`
- 書き込む worker が同時に2人以上：2人目以降は `--worktree new-child --name aidd-0xx`
  - 統合：Manager が子のブランチを現在のブランチへマージ（rebase・force は使わない）
- reviewer：`--worktree current`（統合後の差分を読む）

上限

- 同時に動かす worker：3つまで（`AGENTS.md`）
- spec の置き場所：リポジトリの外の一時ディレクトリ（`mktemp -d`）

## Manager の作業

**Manager はファイルの所有範囲を持たず 統合・台帳・確認だけを行う**

- Orca 上の表示名は親を `Pi Manager N | <内容>`（連番 N）とし、Worker を `Worker | AIDD-0xx <役割>` とする。`worker-start` は `--display-name` と `--task-title` の両方を指定する
- 統合・独立レビュー・対象確認・文書同期を終え、指定 worktree の統合済み状態と未コミット変更なしを確認したものだけを削除する。承認された対象に対し `orca worktree rm --worktree <selector> --delete-branch` を使う（`--force`・archive hooks は使わず、条件を確認できなければ残す）。CLI は `--worktree` selector を要求し、`current` は拒否される。

- 台帳とチケットの更新・区切りコミット：Manager
- 確認コマンド（`./check.sh`）：バッチ末尾に Manager が1回実行
- レビュー指摘の修正と再レビュー：最大2周（`AGENTS.md` 防護柵3）
- worker の返却が `failure` や `escalation`：直す worker を `orca orchestration send` で指示 同じ原因で3回失敗したら計画を見直す
- オーナーの判断が必要：チケットを WAITING_DIRECTOR にして「## 質問」へ書き キューの次へ進む

## 完了報告

`AGENTS.md` の「報告の形式」に従う

- 書き方：`~/.claude/skills/japanese-prose-writing/SKILL.md` を読んでから書く（見出しと項目は「報告の形式」のまま）
- あなたに求めること：番号を付け 先頭の1文で頼むことを書き 理由と提案を続けて「1. はい」で決まる内容を明記
  - 1項目に1つの判断 提案は必ず1つ（複数の判断は番号を分ける）
- 調査だけの回も 結論をチケットか台帳に書いてコミットしてから報告（worker の返却はオーナーに見えない）
- 途中の報告：1文（依頼した相手と待っているもの）
- BLOCKED にしたチケットの解除にオーナーの情報・判断が要る場合：チケットを WAITING_DIRECTOR にして「## 質問」へ書き あなたに求めることで何を頼むかを示す（「なし」にしない）
