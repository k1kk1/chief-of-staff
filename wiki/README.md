# cos の紹介 wiki

**Starlight（Astro）のサイト 原稿は `src/content/docs/*.mdx`（Starlight の部品を使う）**

- 構成の確認用（2026-11-29 時点の内容 今後更新）
- Python パッケージと依存を混ぜない独立したフォルダ

```sh
cd wiki
npm ci          # package-lock.json の版で導入
npm run build   # dist/ へ出力 リンクは starlight-links-validator で検証
npm run dev     # 手元で確認
```

- ページの追加：`src/content/docs/<slug>.mdx` と `astro.config.mjs` の `sidebar`
- ページ間リンク：`<slug>.mdx#見出し` で書く（ビルド時に `/<slug>/#見出し` へ書き換え）
- 型：全ページ「結論（太字1〜2行）→ 図か部品 → 短い説明」 見出しは `##` と `###` だけ 長い節は `<details>` か別ページ
- 部品：流れ・手順は `Steps` 並ぶものは `CardGrid`/`Card` 注意・補足は `Aside` 比較は表 機能×状態は `Tabs`
- 印：`<Tag t="今" />`・`予定`・`未検証`・`例`（`src/components/Tag.astro` 色は固定）
- 図：Mermaid のコードブロック（astro-mermaid） `flowchart TB` で箱は5個ほどまで 大きい図は分ける 色は `src/styles/custom.css` で Starlight の色に合わせる
- 表：2列を基本にする 3列以上で狭くなるものは `Card` か `Tabs` にする
