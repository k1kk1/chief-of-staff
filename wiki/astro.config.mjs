// @ts-check
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import mermaid from 'astro-mermaid';
import starlightLinksValidator from 'starlight-links-validator';

// 原稿（.mdx）は `page.mdx#anchor` で相互リンクする
// サイトでは `/page/#anchor` へ書き換える（リンク検証の前に動く）
// WIKI_BASE（例 /cos-wiki）を指定するとそのパスの下に置ける
const BASE = (process.env.WIKI_BASE || '').replace(/\/$/, '');
function remarkMarkdownLinks() {
	const rewrite = (node) => {
		if (node.type === 'link' && /^[\w-]+\.mdx?(#.*)?$/.test(node.url)) {
			const [file, hash] = node.url.split('#');
			const slug = file.replace(/\.mdx?$/, '');
			node.url = BASE + (slug === 'index' ? '/' : `/${slug}/`) + (hash ? `#${hash}` : '');
		}
		node.children?.forEach(rewrite);
	};
	return (tree) => rewrite(tree);
}

// 表は横スクロールできる枠（.table-scroll）で包む（狭い画面で列が潰れないように）
// 表の中のオプション名（`--since`・`--minute M` など）には .opt を付けて途中で折り返さない
const OPTION = /^--?[A-Za-z][\w-]*(?: \S+)?$/;
function rehypeTables() {
	const text = (node) => (node.type === 'text' ? node.value : (node.children ?? []).map(text).join(''));
	const walk = (node, inCell) => {
		node.children?.forEach((child, i) => {
			// <Tabs> などの MDX コンポーネントの中も辿る
			if (child.type !== 'element') return walk(child, inCell);
			const cell = inCell || child.tagName === 'td' || child.tagName === 'th';
			walk(child, cell);
			if (child.tagName === 'table') {
				node.children[i] = {
					type: 'element',
					tagName: 'div',
					properties: { className: ['table-scroll'] },
					children: [child],
				};
			} else if (inCell && child.tagName === 'code' && OPTION.test(text(child))) {
				child.properties.className = [...(child.properties.className ?? []), 'opt'];
			}
		});
	};
	return (tree) => walk(tree, false);
}

export default defineConfig({
	base: BASE || undefined,
	markdown: {
		remarkPlugins: [remarkMarkdownLinks],
		rehypePlugins: [rehypeTables],
	},
	integrations: [
		mermaid({
			// 色は src/styles/custom.css で Starlight の色に合わせる
			mermaidConfig: {
				themeVariables: { fontSize: '16px' },
				flowchart: { wrappingWidth: 180, nodeSpacing: 30, rankSpacing: 40 },
			},
		}),
		starlight({
			title: 'Chief of Staff（cos）',
			defaultLocale: 'root',
			locales: {
				root: { label: '日本語', lang: 'ja' },
			},
			customCss: ['./src/styles/custom.css'],
			plugins: [starlightLinksValidator()],
			sidebar: [
				{ label: 'Home', link: '/' },
				'getting-started',
				{
					label: '仕組み',
					items: ['architecture', 'memory', 'orchestrator'],
				},
				'usage',
				'commands',
				'tips',
				{
					label: '連携',
					items: ['integrations', 'packs'],
				},
				'dev-style',
				'aidd',
				'glossary',
			],
		}),
	],
});
