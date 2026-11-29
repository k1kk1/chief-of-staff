# cos の紹介 wiki

**Starlight（Astro）のサイト 原稿は `src/content/docs/*.md` の素の Markdown**

- 構成の確認用（2026-11-29 時点の内容 今後更新）
- Python パッケージと依存を混ぜない独立したフォルダ

```sh
cd wiki
npm ci          # package-lock.json の版で導入
npm run build   # dist/ へ出力 リンクは starlight-links-validator で検証
npm run dev     # 手元で確認
```

- ページの追加：`src/content/docs/<slug>.md` と `astro.config.mjs` の `sidebar`
- ページ間リンク：`<slug>.md#見出し` で書く（GitHub で読める形 ビルド時に `/<slug>/#見出し` へ書き換え）
- 図：Mermaid のコードブロック（astro-mermaid）
