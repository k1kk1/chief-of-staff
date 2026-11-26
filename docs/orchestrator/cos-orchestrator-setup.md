# COS オーケストレーターの初期セットアップ

**利用時の共通ルールは `.cos/AGENTS.md` の1か所に置く**

COS Memory の開発に使うルートの `AGENTS.md` と区別する  この手順は COS オーケストレーターを `~/.cos` で利用するためのもの  このリポジトリの開発セッションを Orca で開く規則とは別

## ファイルの役割

| 場所 | 役割 | 内容の管理 |
| --- | --- | --- |
| `.cos/AGENTS.md` | 利用時の共通ルール | 唯一の編集元 |
| `.cos/.hermes.md` | Hermes の読込入口 | `AGENTS.md` への相対シンボリックリンク  独自の指示を書かない |
| `.cos/CLAUDE.md` | Claude Code の読込入口 | `@AGENTS.md` の1行だけ  独自の指示を書かない |
| Pi・Codex | 専用の文書なし | `.cos/AGENTS.md` を直接読む |
| `~/.cos` | 利用時の作業ディレクトリ | このリポジトリの `.cos/` へのディレクトリシンボリックリンク |
| ルートの `AGENTS.md`・`CLAUDE.md`・`.hermes.md` | このリポジトリの開発用 | 利用時のルールの原本にしない |

エージェント別ファイルには同じ規則を複写しない  共通ルールの変更は `.cos/AGENTS.md` だけに行う  導入先プロジェクトではそのプロジェクト自身のルールを読む

## 新しい端末での準備

1. このリポジトリを取得し、`.cos/AGENTS.md`・`.cos/.hermes.md`・`.cos/CLAUDE.md` があることを確認
2. `~/.cos` に既存ファイル・ディレクトリ・壊れたリンクがないことを確認  ある場合は上書きせず内容を調べる
3. `REPO` にこのリポジトリの絶対パスを入れ、`ln -s "$REPO/.cos" "$HOME/.cos"` でディレクトリをリンク
4. `~/.cos` に入り、`readlink ~/.cos`・`readlink .hermes.md`・`cat CLAUDE.md` で参照先を確認  期待値は順に `$REPO/.cos`、`AGENTS.md`、`@AGENTS.md`
5. Hermes は `hermes --in ~/.cos` から起動  Pi・Claude Code・Codex は `~/.cos` を作業ディレクトリとして起動  新規セッションで実際に読まれたルールを確認
6. 対象プロジェクトを登録するときだけ `cos-setup` を使う  `~/.cos/projects/` に対象ルート・委任先・返却方法を記録し、対象のルールを `.cos/AGENTS.md` にコピーしない

リンクや読込に失敗した場合は上書きや代替ファイルの作成で埋めず、起動経路と解決先を調べる

## 読込の境界と確認範囲

`~/.cos` はリポジトリ内の `.cos/` を指すため、実パスの親には COS Memory 開発用のルート `AGENTS.md` と `CLAUDE.md` がある  Pi・Codex・Claude Code は親ディレクトリの指示も読み得る  ルートの `AGENTS.md` 冒頭で COS Memory に適用範囲を限定し、`.cos/AGENTS.md` では COS オーケストレーター利用時の規則を定める  **ファイルを参照する構成は一元化できるが、各エージェントへ投入される全プロンプトが同一とは断定しない**

確認済み：この端末では `~/.cos` と `.cos/.hermes.md` のリンクが解決する  Hermes の `~/.cos` 起動によるルール読込は確認済み

未確認：Pi・Codex・Claude Code の新規セッションでの実際の読込結果  導入先に登録したプロジェクトでの一巡  いずれも確認前に同一文脈として報告しない
