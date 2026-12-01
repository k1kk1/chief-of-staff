# 配布用テンプレートの同期

`src/cos_orchestrator/home/` が原本です。wheel の package data として `cos setup` が使います。`template/` は単体でコピーして使える配布用の実体ファイルです。

原本を変更したら、リポジトリのルートで次を実行し、追加・削除されたファイルも `template/` に反映します。`hermes.md` は原本の `AGENTS.md` と同じ内容にし、`CLAUDE.md` は原本の `CLAUDE.md` を使います。`template/` に隠しファイルを作らないでください。

```sh
cp -R src/cos_orchestrator/home/. template/
cp src/cos_orchestrator/home/AGENTS.md template/hermes.md
PYTHONPATH=src python3 -m unittest tests.orchestrator.test_templates
```

テストはファイル一覧、シンボリックリンクがないこと、別ディレクトリにコピーした全ファイルの内容と原本の一致を確認します。
