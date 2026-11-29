---
title: はじめに
description: 導入から初回設定・プロジェクト登録・最初の依頼まで
---

**`uv tool install` で入れ プロジェクトのフォルダで `cos` を打てば 初回設定から起動まで進む**

- 正本：リポジトリの `README.md` と `docs/orchestrator/cos-orchestrator-setup.md`
- 本ページは要点だけ

## 流れ

```mermaid
flowchart LR
  A[導入<br>uv tool install] --> B[cos<br>初回は setup]
  B --> C[プロジェクト登録]
  C --> D[オーケストレーター起動]
  D --> E[最初の依頼]
```

## 必要なもの

- macOS（毎朝の自動実行は launchd）
- Python 3.11 以上（標準ライブラリだけ）
- Orca（オーケストレーターと作業エージェントのセッションを開く）
- AI エージェントのいずれか1つ以上：Pi・Codex・Claude Code

## 1. 導入

```sh
uv tool install <repo>              # 通常の導入
uv tool install --editable <repo>   # 開発中 リポジトリの変更がそのまま反映
cos --help
```

- uv が無い場合：`brew install uv` または `pipx install <repo>`
- 更新：`uv tool install --reinstall <repo>`（`--editable` なら不要）
- 旧 `cos-memory` コマンドは廃止 公開コマンドは `cos` だけ

## 2. 初回の cos

1. 取り込みを許可するプロジェクトのフォルダで `cos` を実行（`cos start` も同じ）
2. 端末なら `cos setup` の質問に回答
    - 既定のエージェント（`orca agent installed` の一覧から選択）
    - 機能ごとの LLM（オーケストレーター・委任・学習・会話木の要約）
    - 今のフォルダのプロジェクト登録
3. 続けてオーケストレーターが起動

作られるもの

- `~/.cos/config.toml`：既定のエージェント
- `~/.cos/AGENTS.md`：共通ルール
- `~/.cos/projects/<slug>.md`：プロジェクト登録
- `~/.cos-memory/`：記憶の DB と設定（予定：`~/.cos/cos.sqlite3` へ統合 [仕組み](architecture.md#記憶の流れ)）

## 3. プロジェクト登録

- 別のプロジェクトを足す：そのフォルダで `cos setup --register` か `cos start --register`
- 質問なしで設定：`cos setup --register`
- 既存のファイルと登録は上書きしない 何度実行しても増えない
- 許可プロジェクトが無い間は取り込みと学習は動かない

## 4. 確認

```sh
cos status   # 「足りないもの」が「なし」なら完了
```

## 5. 最初の依頼

- 開いたオーケストレーターのチャットに やりたいことを書くだけ
- 依頼の書き方：[Tips](tips.md#依頼の書き方4要素)
- 毎日の流れ：[使い方](usage.md)

任意の設定

- 毎朝の自動学習：`cos schedule install`（[使い方](usage.md#毎朝の自動学習)）
- 返答の形式などの好み：`~/.cos/AGENTS.local.md`（[Tips](tips.md#返答と質問の形式を自分好みにする)）
