// @ts-check
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import mermaid from 'astro-mermaid';
import starlightLinksValidator from 'starlight-links-validator';

// 原稿は GitHub でも読めるよう `page.md#anchor` で相互リンクする
// サイトでは `/page/#anchor` へ書き換える（リンク検証の前に動く）
function remarkMarkdownLinks() {
	const rewrite = (node) => {
		if (node.type === 'link' && /^[\w-]+\.md(#.*)?$/.test(node.url)) {
			const [file, hash] = node.url.split('#');
			const slug = file.replace(/\.md$/, '');
			node.url = (slug === 'index' ? '/' : `/${slug}/`) + (hash ? `#${hash}` : '');
		}
		node.children?.forEach(rewrite);
	};
	return (tree) => rewrite(tree);
}

export default defineConfig({
	markdown: {
		remarkPlugins: [remarkMarkdownLinks],
	},
	integrations: [
		mermaid(),
		starlight({
			title: 'Chief of Staff（cos）',
			defaultLocale: 'root',
			locales: {
				root: { label: '日本語', lang: 'ja' },
			},
			plugins: [starlightLinksValidator()],
			sidebar: [
				{ label: 'Home', link: '/' },
				'getting-started',
				'architecture',
				'usage',
				'tips',
				'integrations',
				'dev-style',
				'aidd',
				'glossary',
			],
		}),
	],
});
