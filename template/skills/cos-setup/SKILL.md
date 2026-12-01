---
name: cos-setup
description: Use when setting up the manager workspace or registering a project and its delegation workflow.
---
# COS オーケストレーターの初期セットアップ

## 目的

`~/.cos` から COS オーケストレーターを起動できるようにし、対象プロジェクトごとの委任方法を登録する。対象の製品、Agent、Manager を既定値にしない。

## 手順

1. 原本リポジトリの `docs/orchestrator/cos-orchestrator-setup.md` で起動入口と読込境界を確認する。作業ディレクトリが `~/.cos` であり、`~/.cos/AGENTS.md` があり（`cos setup` が置く）、`~/.cos/.hermes.md` が `AGENTS.md` を指し、`~/.cos/CLAUDE.md` が `@AGENTS.md` の1行だけであることを確認する。Pi と Codex は `~/.cos/AGENTS.md` を直接読む。リンク切れ、既存ファイルとの衝突があれば上書きせずオーナーに報告する。
2. `~/.cos/projects/` に既存の登録があれば読む。なければ空のまま始める。製品原本の `src/cos_orchestrator/home/`、同期テストで原本と照合する実ファイルの配布コピー `template/` と対象プロジェクトのルートは区別する。
3. オーナーが対象を指定したら、実在するディレクトリを確認し、そのプロジェクトの `AGENTS.md` / `.hermes.md` と利用可能な CLI・スキルを調べる。対象プロジェクトの指示を COS オーケストレーター全体の指示と混同しない。
4. 登録前に、プロジェクトの名前・絶対パス・委任先（Pi、Claude Code、その他）・起動時の作業ディレクトリ・委任の入口・返却の読み方・完了確認・変更してはいけない対象をオーナーと確認する。未指定の委任先や権限は推測しない。
5. 登録済みの `~/.cos/projects/<slug>.md` と対象ルートの `.cos/project.toml` を読む。後者には説明、Memory の ID・入口、`[[skills]]` の `path`・`usage` を記せる。`root` と `skills.path` の相対パスは登録ルート基準。新規 `root` は `.`、skills は相対パスを推奨し、既存の絶対パスも使える。実体が対象ルート内の通常ファイルと確認したスキルだけ必要に応じて読む。外部・欠落・破損リンクは明示的な確認なしに読まず、共有 skills へ登録・コピーしない。Memory は利用可能なら project scope の MCP を使い、ファイル入口は一致を証明できなければ確認不能とする。既存ファイルは上書きせず、不足や破損は確認不能として利用者に案内する。Memory の権限は `memory.toml` の `[[projects]]` が正本。詳細はセットアップ文書の形式を参照する。
6. 起動や外部書き込みなしで登録内容・パスを読み返し、COS オーケストレーターの作業ルートと対象ルートが区別されていることを確認する。実際の委任はオーナーの依頼があったときに行う。

## 登録ファイルの形

```markdown
# <プロジェクト名>
- ルート: ~/src/example
- 主な成果: <何を扱うか>
- 委任先: <agent / CLI / skill>
- 委任時の作業ディレクトリ: ~/src/example
- 起動: <確認済みのコマンドまたは手順>
- 返却: <取得・照合手順>
- 変更範囲・承認事項: <対象固有の条件>
- 未確認: <実行していない事項>
```

このスキルはセットアップと登録だけを行い、製品の作業を勝手に開始しない。個別タスクでは登録内容を読み、4要素の brief を作ってから委任する。
