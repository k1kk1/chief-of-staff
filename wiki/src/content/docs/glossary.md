---
title: 用語集・FAQ
description: 用語とよくある疑問
---

**cos の文書と会話で使う言葉と よくある疑問**

## 用語集

| 用語 | 意味 |
| --- | --- |
| cos | Chief of Staff の公開コマンド |
| COS Orchestrator | 依頼を整理して委任し 返却を照合する自律エージェント |
| COS Memory | 全セッションの会話を蓄積し 知識と過去の調査を渡す層 |
| 全体用 | 範囲に制限のないオーケストレーター（`COS Orchestrator \| 全体`） |
| プロジェクト用 | 登録したプロジェクトだけを担当するオーケストレーター（`COS Orchestrator \| <slug>`） |
| slug | プロジェクトの登録名（`~/.cos/projects/<slug>.md`） |
| 4要素 | Goal・Context・Constraints・Done when |
| Done when | 達成を確かめられる完了条件 |
| 照合 | 返却を Done when と1件ずつ照らすこと |
| Manager | AIDD の台帳を動かす親セッション |
| Worker | 1チケットを担当する作業セッション |
| 子ワークスペース | ワーカーが使う委任ごとの worktree |
| Task Workspace | 今の `cos delegate` が作る委任ごとの作業場所 |
| 共通ルール | `~/.cos/AGENTS.md` 全端末で同じ利用時のルール |
| AGENTS.local.md | 端末ごとの個人の好み（追跡外） |
| パック | 道具ごとの起動・返却の処理（予定 COS-015） |
| 秘匿化 | 秘密情報を `[REDACTED:…]` へ置き換える処理 |
| 知識 | 会話から learn が作る短い文 公開と取り消しができる |
| learn | 会話から知識を作る処理（`cos learn`） |
| digest | 今の learn の入力の要約（予定：廃止） |
| 会話木 | 会話を二分木にした記憶（今は v0.x 予定は v2） |
| 葉 | 発言1件 |
| view | ログ全体を覆う行の列 古いほど粗い |
| 畳む | view の兄弟2行を親1行に置き換えること |
| 入口 | view をエージェントへ渡す仕組み（起動の指示・hook・Pi 拡張） |
| 道具 | MCP サーバーの `memory_*` |
| returns/ | 予定の返却の置き場所（作業フォルダの下） |

## FAQ

**どのエージェントで使えるか**

- Pi・Codex・Claude Code のいずれか1つ以上
- 会話木への記録：今は Claude Code で起動したオーケストレーターだけ 予定は全エージェント種

**会話はどこへ送られるか**

- 取り込みと保存は端末の中（秘匿化してから保存）
- learn と要約だけ サブスクリプション内の実行役へ要約を送る 従量課金は使わない

**知識が間違っていたら**

- `cos knowledge revoke <id> --reason "理由"`
- 次の起動に含まれず 次の learn で再提案しない

**設定をやり直したい**

- `cos setup` をもう一度（変えた項目だけを書き換える）
- 作り直すなら `~/.cos/config.toml` を消してから `cos setup`

**別のプロジェクトを足したい**

- そのフォルダで `cos setup --register`

**今と予定の区別は**

- 各ページの「今」「予定」の見出しと印で区別
- 予定の正本：リポジトリの `docs/orchestrator/memory-v2.md` と COS-015 の仕様書（未統合）

**困ったとき**

- [Tips](tips.md#困ったとき)
