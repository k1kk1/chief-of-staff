# 4役のモデルと役割ファイル（Pi 版）

**モデルは `.codex/agents/*.toml` と同じ OpenAI の系統 プロバイダーは `openai-codex`**

| 役割 | `--model` | `--effort` | 役割の本文 | 使う場面 |
|---|---|---|---|---|
| Manager | `openai-codex/gpt-6.1-terra` | medium | このスキル | 切り出し・委任・統合・確認 |
| aidd_dev_mid | `openai-codex/gpt-6-luna` | medium | `.claude/agents/aidd_dev_mid.md` | 通常の実装と統合 |
| aidd_dev_junior | `openai-codex/gpt-6-luna` | medium | `.claude/agents/aidd_dev_junior.md` | 局所的な修正と light のバッチ |
| aidd_reviewer | `openai-codex/gpt-6-luna` | medium | `.claude/agents/aidd_reviewer.md` | 実装者と別のレビュー |
| aidd_designer | `openai-codex/gpt-6-astra` | high | `.claude/agents/aidd_designer.md` | UI・UX・ビジュアル設計だけ（防護柵4） |

役割の本文の使い方

- worker には本文（frontmatter の下）に従わせる
- frontmatter の `model`・`effort`・`tools` は Claude Code 用なので無視させる
- reviewer の読み取り専用は指示上のルール（Pi に強制の仕組みはない）

モデルの確認

- 使えるモデルは `pi --list-models openai-codex` で確認
- 一覧に無いモデルは黙って代替しない（`AGENTS.md`）Manager がオーナーへ報告する
