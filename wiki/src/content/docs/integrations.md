---
title: 連携
description: Orca での今の動きと予定の拡張パック
---

**今は Orca を前提に動き 予定では Orca・herdr などの道具ごとの処理を入れ替えられるパックへ移す**

## 今の Orca での動き

```mermaid
flowchart TB
  O[COS Orchestrator 全体 or slug] -->|orca worktree create| WS[子ワークスペース<br>1チケット1つ]
  WS -->|orca agent launch| W[Worker 件名]
  W -->|orca orchestration send| O
```

**子ワークスペース**

- ワーカーは1チケットにつき1つの子ワークスペース（worktree）で作業
- 今の `cos delegate`：Task Workspace と Orca の worktree を作り `orca agent launch` で起動
- 登録元の未コミットの変更は含まれない 必要な変更は委任前にコミット

**タブ名**

- `cos start` がオーケストレーターに `COS Orchestrator | 全体` か `COS Orchestrator | <slug>` を付ける
- 会話木は `COS Orchestrator |` で始まるタブだけを取り込む（今は Claude Code で起動した会話だけ）
- ほかのセッションの例（オーナー）：`Pi Manager N | …`・`Worker | …`

**古いタブ**

- `cos start --new` で開き直したとき 同じ名前の古いタブを付け替える
- 設定：`~/.cos/config.toml` の `[orca]` に `stale_tab = "旧 | {title} {until}まで"`
- 未設定なら付け替えない 古いタブは閉じない

**orchestration send**

- ワーカーは終わったら オーケストレーター宛てに結果を通知

```sh
orca orchestration send --to <宛先> --type status --subject "<件名> の結果" --body-file <file>
```

- 判断が要るときは `--type question` で1問だけ
- 通知や収集だけでは完了扱いにしない 照合で完了を決める

## パック（予定 COS-015）

**1つの道具＝1つのパック `~/.cos/hosts/<名前>/` 入れ替えはフォルダの差し替え**

```mermaid
flowchart LR
  R[共通ルール<br>~/.cos/AGENTS.md] --> P[パックの起動ルール<br>~/.cos/hosts/*/AGENTS.md]
  P --> L[AGENTS.local.md]
```

**Orca パック**

- 子ワークスペースでワーカーを起動（`orca worktree create` → `orca agent launch`）
- タブ名の役割接頭辞
- 開き直し時の古いタブの付け替え
- 返却の追加の届け方：`returns/` に書いた後 `orca orchestration send` で知らせる
- `cos start`：Orca のタブを開いて名前を付ける近道

**herdr パック**

- herdr のペインでワーカーを起動（`herdr pane split` → `agent start` → `agent prompt`）
- 返却は共通形（`returns/`）だけ
- 要検証：herdr 0.9.5 の実機で未確認

**ほかのツール用パックの作り方**

```text
~/.cos/hosts/<名前>/
  AGENTS.md   起動ルール（ワーカーの起動・返却の届け方・タブ名）
  pack.toml   名前・版・必要な CLI・補助コマンドの一覧
  skills/     道具を使う手順のスキル（任意）
  bin/        補助コマンド（任意 決まった処理だけ）
```

- 共通ルールに製品名を書かない
- 委任の約束（4要素・返却の共通形・照合）はパックで上書きしない パックは届け方を足すだけ
- 入れ方：`cos setup --host <名前>`（既存のファイルは残す）
- 外し方：`cos setup --host <名前> --remove`
- 置き場所の細部・ファイル名は推奨案（未承認）

**返却の共通形**

- 置き場所：`<作業フォルダ>/returns/<YYYYMMDD-HHMM>-<件名>.md`（推奨案）
- 中身

```text
結論:
完了条件: 1 済 / 2 済 / 3 未（理由）
ブランチとコミット:
未検証:
オーナーに決めてほしいこと:
```
