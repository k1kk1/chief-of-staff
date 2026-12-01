# COS Memory v2 全セッションの記憶 仕様書（要件と設計）

> **版**：v0.4（COS-020 2026-11-29〜30 のオーナー確定事項を反映：入口の付け方・役割ごとの中身・範囲・移行の結果・定期実行の同期・tool と return の取込・開発中の検証）
> **更新日**：2026-11-30
> **作成日**：2026-11-29
> **置き換える資料**：`docs/memory/conversation-tree-requirements.md`・`conversation-tree-basic-design.md`・`conversation-tree-detailed-design.md`（会話木 v0.x） 旧資料は経緯として残し 実装は本書に従う
> **上位資料**：`docs/memory/requirements-v1.3.md`（本書と食い違う項目は §10 で扱う）
> **決定区分**
> - 確定方針：オーナーが承認した骨格 1〜6（2026-11-29）・主語の変更・ログ間の参照・要約の統合と learn の入力・DB を1つ・要約の日次上限・Hermes を取り込まない（いずれも 2026-11-29 COS オーケストレーター経由）
> - Q1 本文の保存：確定（2026-11-29 保存する 本文は別の表 §6.2）
> - 確定方針（COS-020 2026-11-29〜30）：入口を作業フォルダのプロジェクト設定に置く（§6.6）・役割ごとの中身（§6.6.1）・範囲の決め方（§6.8）・移行の結果（§6.1）・定期実行の同期と worktree の照合（§8）・tool と return の取込（§6.2）・開発中の検証（§12） 状態は §3.1
> - 推奨案：本書の数値・形式・手順 未承認
> - 要検証：実機・実測が必要な項目（本文に明記）

**COS Memory を「全セッションの会話をセッションごとの二分木で蓄積し どのエージェントからも同じ道具でたどれる層」に作り直す**

- 木と view は OptChat と同じ形（node(l,i) は 2^l 件 1行 512B 古いほど粗い）
- 要約は view が予算を超えて畳むときだけ作る（親を前もって作らない）
- 要約は木の「畳むときの要約」1つだけ view と learn の両方が使う（機械的な digest は廃止）
- 毎ターンの見え方はエージェント別の入口で渡す（Pi は入力の差し替え Claude Code・Codex は hook）
- たどるのは MCP の道具だけ（md ファイル・grep は使わない）
- DB は1つ `~/.cos/cos.sqlite3`（知識・木・本文）（`~/.cos` は普通のフォルダ）

## 1. 目的と範囲

目的

- すべてのセッション（オーケストレーター・AIDD Manager・ワーカー・Pi / Claude Code / Codex / Hermes）の会話を失わずに蓄積する
- 各セッションが自分の会話を view で常に見渡す
- オーケストレーターが自分以外のセッションの木もたどる（自律エージェントは自分の会話しか持てない その不足を COS が補う）
- learn（知見・スキルの獲得）と過去の調査の読み出しの両方の材料にする

範囲

- 要件・設計判断・データ・渡し方・道具・移行・廃止・検証・実装チケット案

範囲外

- コードの変更（本書は文書だけ）
- 知識の表の構造（同じ DB の別の表のまま 葉から参照）
- learn の判定・公開の手順（入力だけを木へ切り替える §6.11）
- 安全境界の評価（`AGENTS.md` 2026-11-24 の決定でスコープ外）

## 2. 用語

- ログ：1つの会話の発言の列 0 から連番 i を振る
- セッション会話：エージェントの1セッション＝1ログ（Manager・ワーカーなど）
- オーケストレーター会話：オーケストレーター1体＝1ログ（再起動で増えるエージェントのセッションを連結する）`orch:global`・`orch:project:<slug>`
- node(l,i)：ログの i·2^l 番から 2^l 件をまとめた1行 表記は `id+n`（id = i·2^l n = 2^l）
- 葉：node(0,i) 発言1件
- 親：node(l,i) l≥1 子は node(l-1,2i) と node(l-1,2i+1)
- view：ログ全体を欠落・重複なく覆う node の列を1行ずつ並べたもの 古いほど粗い
- 畳む：view の隣り合う兄弟2行を親1行に置き換える
- 入口：view をエージェントへ渡す仕組み（Pi 拡張・hook・起動の指示）
- 道具：MCP サーバー `cos-memory` が出す `memory_*`

## 3. 現状とコンセプトのずれ

**今の実装はオーケストレーターの会話だけを木にしており 全セッションの記憶になっていない**

計測（2026-11-29 この端末の `~/.cos-memory/companion.sqlite3` を読み取り専用で集計）

| 項目 | 値 |
| --- | --- |
| 会話木の会話 | `main` 682 件（575,273 B 2026-11-21〜11-28 Hermes 由来）・`cos-orchestrator:global` 4 件 |
| 要約待ち（`ct_work`） | ready 266・retry_wait 2（計 268） |
| 作成済みの親 | concat 138・summary（葉）65 |
| 最新 view | `main` 87,884 B（682 件）・global 115 B |
| 取込元（知識用の ingest） | claude_code 156・codex 63・Pi 0（COS オーケストレーターの集計 2026-11-29） |
| 知識・スキル | 知識 87・スキル 0（同上） |

ずれ

| 観点 | 今 | v2 |
| --- | --- | --- |
| 対象 | オーケストレーターの会話だけ | 全エージェント種の全セッション |
| Pi | 取込なし（AIDD-094 未着手） Manager・ワーカーの大半が未蓄積 | 最初のチケットで取り込む |
| 要約 | 兄弟がそろうと親を前もって作る（`tree.py:114` `grow_parents` `tree.py:129` で `ct_work` へ） 上限で止まり 268 件待ち | 畳むときだけ作る |
| 入口 | `index.md` を起動の指示へ貼る（`start.py:34` `start.py:40-69`） 他プロジェクトの md と取り違える | view を入口から渡す index.md は廃止 |
| 毎ターン | 渡さない（起動時だけ） | Pi は毎回 Claude Code・Codex は hook |
| たどり方 | CLI `ct view/expand/search/ask/origin` md | MCP の道具だけ |
| 本文 | ログへ複製しない（OD-03） 葉の短文だけ | 秘匿化した本文を別の表に保存（Q1 確定 §6.2） |
| 要約 | 会話木の要約と learn 用の機械的な digest（`compress/digest.py` 4,000 字）の2系統 | 木の畳みの要約1つ learn は木の枝を描いて使う |
| DB | `companion.sqlite3`（知識・digest・ct_*） | `~/.cos/cos.sqlite3` 1つ |
| 置き場所 | `~/.cos`（原本へのリンク）と `~/.cos-memory` | `~/.cos/` だけ |

上の表と計測は 2026-11-29 の v2 着手前の状態 着手後の状態は §3.1

### 3.1 実装の状況（2026-11-30）

**v2 の骨格は実装済み tool と return の取込だけが実装中（AIDD-126）**

実装済み

| 項目 | 本書 | 根拠 |
| --- | --- | --- |
| 入口を作業フォルダのプロジェクト設定に置く | §6.6 | AIDD-114 DONE・`src/cos_orchestrator/start.py:323-384` |
| 役割ごとの view・地図・差分 | §6.6.1 | AIDD-118 DONE・`src/cos_memory/entry_policy.py:9-13` |
| DB を `~/.cos/cos.sqlite3` へ移行 | §6.1 | AIDD-115（実移行 2026-11-29 20:15 チケットは IN_PROGRESS） |
| 定期実行が `cos chat sync` を呼ぶ | §8 | AIDD-122 DONE・`src/cos_memory/cli.py:1530` |
| 会話の cwd・project の保存と修復 | §6.8 | AIDD-121 DONE・`4846f49` |
| 外部 worktree の会話を git common-dir で登録 project へ照合 | §6.8 | AIDD-124 受け入れ条件2・`01cdedb`・`src/cos_memory/chat/ingest.py:249-301` |

実装中

| 項目 | 本書 | 根拠 |
| --- | --- | --- |
| tool・return の取込 | §6.2 | AIDD-126 IN_PROGRESS（ブランチ `k1kk1/AIDD-126` main へ未統合） |

現状とのずれ（tool と return）

- 仕様（§6.2 kind）：tool と return の取込は必須
- 現状：この端末の `~/.cos/cos.sqlite3` の `messages` は tool 0 件・return 0 件（2026-11-30 読み取り専用で集計 user 1,310・talk 2,190・delegate 5）
- 原因：main の取込は user と assistant の発言だけを読む return は行に明示の参照（`cos_memory_ref`・`sender_session_id`）があるときだけ（`src/cos_memory/chat/ingest.py:104-114`）
- Pi・Claude Code・Codex の3形式すべてで tool・return の取込が未実装と合成調査で確認（AIDD-126 起票時）

## 4. 調査結果（未確認だった点）

### 4.1 Pi：毎回の入力を差し替えられる

**確認済み 拡張機能の `context` イベントで LLM 呼び出しごとに会話を差し替えられる**

根拠（この端末の Pi 1.6.0 `@earendil-works/pi-coding-agent`）

- `docs/extensions.md:353-356`：LLM 呼び出しごとに `context` → `context_with_system` の順で呼ばれる
- `docs/extensions.md:815-827`：`context` は system を除く会話の写しを受け 返した列で置き換える Pi が system prompt と道具の宣言を先頭へ戻すので 差し替えで道具は消えない
- `docs/extensions.md:829-844`：`context_with_system` は system を含む全体を置き換える 先頭の system を落とすとエラー
- `dist/core/extensions/types.d.ts:1235` `:1242-1243` `:1249` `:1271`：`session_before_compact`・`context`・`context_with_system`・`before_agent_start`・`registerTool`
- `docs/mcp.md:32` `:77`：Pi は MCP を内蔵 `~/.pi/agent/mcp.json` 道具名は `mcp__<server>__<tool>`

pi-optchat の仕組み（`c1c4cac` README・`src/index.ts`・`src/core/memory.ts` 行番号は未取得 記号名で参照）

- `context_with_system` で毎回の入力を「view＋今の実行＋直前のやりとり」へ置き換える
- `before_agent_start` で system prompt へ記憶の規則を入れる
- `session_before_compact` で `{cancel:true}` を返し Pi の圧縮を止める
- `message_end` で発言を記憶へ記録する
- `registerTool` で `zoom`・`date` を出す
- 要約は前もって作る（8件並列）
- 実行中に文脈がモデルの窓の 30% を超えたら view を作り直す
- 書き手はプロファイルごとに1プロセス（`docs/connected-windows.md`）

本書の採用

- `context` を使う（system と道具を Pi に任せられ 先頭の system を壊さない）
- 規則は `before_agent_start` で入れる
- 道具は拡張の `registerTool` ではなく MCP（全エージェントで同じ道具）

### 4.2 Codex：ターンごとに文脈を渡せる

**確認済み（文書と版の文字列） hook の `UserPromptSubmit` で毎ターン `SessionStart` で起動・再開・圧縮のたびに文脈を足せる 差し替えはできず履歴へ積まれる**

根拠

- `codex features list`（codex-cli 0.170.0）：`hooks  stable  true`
- https://learn.chatgpt.com/docs/hooks（`developers.openai.com/codex/hooks` からの転送 2026-11-29 取得）
  - イベント：SessionStart・UserPromptSubmit・PreToolUse・PostToolUse・PreCompact・PostCompact・Stop ほか
  - SessionStart の matcher：`startup`・`resume`・`clear`・`compact`・`fork`
  - SessionStart・UserPromptSubmit：「Plain text on `stdout` is added as extra developer context」 JSON は `hookSpecificOutput.additionalContext`
  - 上限：「Codex limits each model-visible hook-output message to roughly 2,500 tokens」 超えた分はファイルへ移し 先頭と末尾の抜粋に置き換え
  - 上限の変更：ハンドラーごとの `additionalContextLimit`（0 で無制限）
  - 圧縮の後：`source: "compact"` の SessionStart が次のモデル要求の前に動く
  - 既定の timeout：600 秒
  - 置き場所：`~/.codex/hooks.json`・信頼済みプロジェクトの `.codex/hooks.json`・`config.toml` の `[hooks]`
  - 信頼：利用者が確認した hook だけが動く（ハッシュで管理 変わると止まる）
  - AGENTS.md：起動時に1回だけ読む
- 実機の版の確認：`/opt/homebrew/Caskroom/codex/0.170.0/bin/codex` に `additionalContextLimit`（15 か所）・`UserPromptSubmit`（16 か所）の文字列がある
- この端末の `~/.codex/hooks.json` に SessionStart・UserPromptSubmit ほか9種が登録済み（Orca の hook）

未確認

- `-c` で起動時だけ hook を足せるか（利用者の `~/.codex` を書き換えずに済むか）**要検証**
- MCP の道具の出力の上限 **要検証**

### 4.3 Claude Code：hook で渡せる量と時点

**確認済み（文書） SessionStart（startup・resume・clear・compact・fork）と UserPromptSubmit で文脈を足せる 1回 10,000 文字まで 超えると先頭 2,000 文字とファイルのパスになる**

根拠（https://code.claude.com/docs/en/hooks 2026-11-29 取得 Claude Code 2.1.311）

- SessionStart：stdout か `hookSpecificOutput.additionalContext` を会話の先頭の前に足す
- UserPromptSubmit：`additionalContext` を送信した入力と一緒に足す（毎ターン 自動のターンでも動く）
- 上限：`additionalContext`・`systemMessage`・stdout は 10,000 文字 超えると session ディレクトリのファイルへ移し パスと先頭 2,000 文字の抜粋に置き換える（変更する設定は文書になし）
- timeout：既定 600 秒 UserPromptSubmit は 30 秒
- PreCompact：stdout は圧縮の要約への指示になる 圧縮を止めることもできる
- MCP の道具名：`mcp__<server>__<tool>`
- 起動時だけの設定：`claude --help:228` `--settings <file-or-json>`・`:133` `--mcp-config` 利用者の `~/.claude/settings.json` を書き換えずに hook と MCP を足せる

### 4.4 OptChat の数値（参考）

https://gist.github.com/VictorTaelin/91837951a5ce5b38f341ec1ba1df6449/3c190e06f34aba0c69f49042c526093269604935（題名 UniiChat 節で参照 行番号は未取得）

- §2：node(0,i) は発言1件 512B 以内 512B 以内の発言はモデルを呼ばずそのまま 128B では役に立つ行を書けなかった
- §3：view は `id+n|text`（改行は空白） 128,000B を超えたら最も due の大きい兄弟から 64,000B 以下まで畳む due = (T − last) / 2^l 同点は古い方 平均約 96KB
- §3：要約は前もって作る（最大8並列） ターンは前の要約の完了を待つ
- §5：`zoom(id,n)` は1行を作った2行へ開く `zoom(id,1)` は発言全体 `date(id)` は日時
- §5 規則：必要な情報は view の最新の言及から展開して探す
- §6：毎回の入力は [道具][system][view][新しい発言] ターンをまたいで残るのは view だけ
- 要約は安いモデル 512B を超えたら最大5回やり直し 最も短いものを使う

コピーの禁止（`AGENTS.md`）

- OptChat・pi-optchat のコード・プロンプトは写さない 本書は抽象仕様 実装は独自に書き テストで確かめる
- 規則の文は §7.2 で独自に書く

## 5. 要件

区分：確定（オーナー承認の骨格）・推奨（本書の案）・要検証

| ID | 区分 | 要件 | 受け入れの判定 |
| --- | --- | --- | --- |
| M2-FR-01 | 確定 | 全エージェント種のセッションの会話をセッションごとのログへ取り込む（Pi・Claude Code・Codex・Hermes） | 取込の後 種別ごとのセッション数が原ログの数と一致する |
| M2-FR-02 | 確定 | オーケストレーター1体の会話は再起動をまたいで1本のログ | 2回起動した後も `orch:global` は1本で 連番が続く |
| M2-FR-03 | 確定 | 木は二分木 node(l,i) は 2^l 件 1行 512B 以内 512B 以内の発言は原文 | 葉・親の行がすべて 512B 以内 短い発言の葉が原文と一致 |
| M2-FR-04 | 確定 | 親を前もって作らない 畳むときだけ要約する | view が予算内の間 要約の呼び出しが 0 回 |
| M2-FR-05 | 確定 | view は予算内で古いほど粗い ログ全体を欠落・重複なく覆う | view の各行の範囲をつなぐと 0〜T−1 になる 大きさが予算以下 |
| M2-FR-06 | 確定 | Pi は毎回の入力に view を渡す（OptChat と同等） | 偽の LLM で記録した入力の先頭の会話が view |
| M2-FR-07 | 確定 | Claude Code は SessionStart（startup・resume・compact）と UserPromptSubmit で渡す | hook の出力が仕様の形 上限以内 |
| M2-FR-08 | 確定（手段は調査で追加） | Codex は SessionStart と UserPromptSubmit の hook で渡す | 同上 |
| M2-FR-09 | 確定 | たどるのは MCP の道具だけ md を読ませない grep させない | 規則と入口の文に md のパスが現れない |
| M2-FR-10 | 確定 | 道具はセッションをまたいで使える（一覧・検索・view・zoom・date） | 別セッションの id で zoom が返る |
| M2-FR-11 | 確定 | 範囲：全体用のオーケストレーターは全セッション プロジェクト用はその project のセッションだけ | プロジェクト用から他 project のセッションを指すと「範囲外」 |
| M2-FR-12 | 確定 | index.md を廃止する | 起動の指示と `~/.cos` に index.md がない |
| M2-FR-13 | 確定 | 知識は木と別の表のまま（同じ DB） 葉から知識を参照し 知識の出どころは木の位置 | 葉の参照から知識 ID と版が返る 知識の出どころが log と範囲 知識本文は木にない |
| M2-FR-14 | 確定 | 記憶の書き手は1つ | 同時に2つの取込を起動しても連番に欠落・重複がない |
| M2-FR-15 | 確定 | DB は `~/.cos/cos.sqlite3` 1つ（知識・木・本文） `~/.cos` は普通のフォルダ 共通ルールは `cos setup` が置く | setup の後 `~/.cos` がリンクでなく `.sqlite3` が `cos.sqlite3` だけ |
| M2-FR-16 | 確定（Q1 2026-11-29） | 秘匿化した本文を取込時に別の表へ保存し `zoom(id,1)` と検索は原ログが消えても動く view・畳み・道具の一覧は本文の表を読まない | 原ログを消した後も zoom(id,1) と検索が本文を返す 本文の表を読めなくしても view の描画と `memory_logs` が成功する |
| M2-FR-18 | 確定（2026-11-29 オーナー承認） | セッションの木は独立のまま ログ間の参照を持つ（委任・返却の葉 ⇔ ワーカーの log）両向きに引ける 決められない参照は未リンクとして残す | 委任の見本で delegate の葉から委任先の log へ ワーカーの log から起動元の葉へ移れる 対応の無い見本は未リンクと表示 |
| M2-FR-17 | 確定（上限 2026-11-29） | 要約は既存の実行役（サブスクリプション内）だけ 日次の上限 200,000 トークン（learn とは別枠）で止まり 従量課金を使わない | 上限に達すると要約の呼び出しが止まり 未要約の行で view が出る learn の上限は減らない |
| M2-FR-19 | 確定（2026-11-29） | 要約は木の畳みの要約1つ view と learn が共用する 機械的な digest は廃止 | 要約を作る経路が畳みだけ `digests` の表と digest の生成がない |
| M2-FR-20 | 確定（2026-11-29） | learn の入力は木 区間の境目は今の区切りのまま 中身は区間を覆う木の枝を 4,000 字の予算で描いたもの | learn の入力が 4,000 字以内で 区間の全件を欠落・重複なく覆う |
| M2-NFR-01 | 推奨 | 入口の処理（取込＋view の描画）はモデルを呼ばず 1 秒以内（682 件規模） | 計測の値 |
| M2-NFR-02 | 推奨 | ログ・木・view は原ログから作り直せる（本文を保存するので DB だけからも作り直せる） | 作り直した view が同じ |

## 6. 設計

### 6.1 置き場所

ルール配置は後の [承認済み設計](cos-orchestrator-setup.md#共通スコープ個人ルール) が優先する（実装統合前）。以下の図と移行結果は当時の記録であり、旧 `CLAUDE.md` や `AGENTS.local.md` を新規生成・自動参照する設計ではない。

**`~/.cos` を利用者のフォルダ（0700）にし DB は `~/.cos/cos.sqlite3` 1つ（2026-11-29 オーナー決定）**

```text
~/.cos/                  普通のフォルダ 0700（原本 .cos へのリンクをやめる）
  AGENTS.md CLAUDE.md    共通ルール cos setup が原本から置く（COS-010）
  skills/                同上
  config.toml AGENTS.local.md local/ state/ projects/   利用者のもの（今のリンク先から移す）
  cos.sqlite3            DB 1つ：知識・スキル・learn の作業・ログ・本文・木・view
  memory.toml            旧 ~/.cos-memory/config.toml（名前だけ変える）
  redact.key lock logs/ backups/ dashboard/ projection/   旧 ~/.cos-memory から
```

- 既定の `COS_MEMORY_HOME` を `~/.cos` に変える（`src/cos_memory/config.py:16-18`） 環境変数の上書きは残す
- 0700・リンク禁止の確認（`config.py:220-227`）は `~/.cos` に効く ほかのユーザーが読めないようにする
- 記憶の設定を `config.toml` へ合わせない理由：記憶の設定にも `[[projects]]` があり オーケストレーターの `projects/` と意味が違う（合わせるのは後の判断）
- DB を1つにする利点：知識の出どころ（木の位置）と木を同じトランザクションで書ける 控え・移行が1ファイル

移行の結果（この端末 AIDD-115 実施 2026-11-29 20:15）

- `~/.cos`：普通のフォルダ（0700 リンクではない）
- DB：`~/.cos/cos.sqlite3`
- 記憶の設定：`~/.cos/memory.toml`（`src/cos_memory/config.py:200-203`）
- 旧 home：名前を変えて保持（`~/.cos-memory.pre-v2-20261129T201751`）
- 全体の控え：`~/.cos-memory.backup`
- 元のリンク：`~/.cos.pre-v2`
- 共通ルール（`AGENTS.md`・`CLAUDE.md`・`skills/`）：原本の写し 原本を更新しても `~/.cos` へ自動では反映されない
- 残る確認：移行後の定期 learn（07:00）の結果（AIDD-115 の進捗 チケットは IN_PROGRESS）

書き手は1つ

- 書くのは `cos_memory.chat` の書き込み関数だけ（取込・畳み・要約の保存）
- 直列化は `~/.cos/lock`（既存の `lock` をそのまま 知識の書き込みと同じ錠）
- エージェント・道具・hook は書かない 入口（Pi 拡張・hook）は `cos chat turn` を呼び そのコマンドが錠を取って取り込む
- MCP サーバーは読み取りだけ（畳みが必要なら要求を記録し 書き手が処理）

### 6.2 データ

**本文は重いので別の表に分け 属性・木・view は本文を読まずに動く（Q1 2026-11-29 オーナー決定）**

表（`cos.sqlite3` に足す 推奨案 名前は実装で確定 知識・learn の既存の表と同じ DB）

| 表 | 内容 |
| --- | --- |
| `logs` | log_id（`orch:global`・`orch:project:<slug>`・`session:<agent>:<id>`）・agent・project・題名・作成・最終・件数 T |
| `log_sources` | log_id ⇔ 原ログ（Pi JSONL・Claude Code JSONL・Codex rollout・Hermes DB）の対応と取込位置（バイト位置か rowid） オーケストレーター会話は複数のセッションが1本へ |
| `messages` | 軽い属性だけ：(log_id, i)・kind・日時・バイト数・原ログの位置と識別情報・body_id |
| `message_bodies` | body_id（秘匿化した本文の hash）→ 秘匿化した本文 同じ本文は1行（重複を除く） 取込時にコピー |
| `nodes` | (log_id, l, i)・行（512B 以内）・作成の方法（原文・抜粋・要約）・モデル・作成日時 一度作ったら書き換えない |
| `refs` | (log_id, i) → 知識 ID＋版・タスク ID・log（参照先の log_id 未リンクは状態 `unlinked`）§6.9 |
| `views` | log_id・予算・行の並び（(l,i) の列）・T・作成日時 最新だけ使う |
| `fold_queue` | 畳みに要る要約の要求（log_id, l, i）・優先度・試行・次回・失敗理由 |
| `message_bodies_fts` | `message_bodies` に付ける全文検索（FTS5） |

M2-1 の後続が使う最小契約

- log はセッション単位で `session:<agent>:<native-session-id>`、発言は `(log_id, seq)` の 0 始まり連番。発言は日時・安定 source ID・source position・source UID で整列し、遅着した古い発言の取込時は連番を振り直して参照の seq も追随させる。source の識別子は入力元種別と正規化パスから安定して作る
- `message_bodies.body_id` は秘匿化済み UTF-8 本文の SHA-256。`messages.body_id` から原ログがなくても本文を取得し、同じ本文は共有する
- `log_sources` は log と入力元を対応づける。`cos chat sync` は冪等で、時間予算内に処理できない行を残して次回に続ける。2 秒は1回の処理の目安であり、入力ファイルの読込・解析時間を含む厳密な実時間上限ではない
- `refs` は `(source_log_id, source_seq)` から `target_log_id` への参照を持つ。確定した log ID の一致だけを `linked` とし、不明・未到着は `unlinked` と候補を保持する。逆引きは `target_log_id` で行い、曖昧な cwd・時刻・タイトルから自動リンクしない

本文の表を読む処理（これ以外は読まない）

- `memory_zoom(log,id,1)`：発言の全文
- `memory_search`：全文検索
- 葉の作成：512B 以内なら原文 超えるなら抜粋（作った行は `nodes` に残り 以後は読まない）
- 親の要約（l=1）の入力：子2件の本文（畳むときだけ）

本文の表を読まない処理

- view の描画と畳みの選択（`nodes`・`messages` の属性・`views` だけ）
- `memory_view`・`memory_zoom(n>1)`・`memory_date`・`memory_logs`・`memory_origin`
- 入口の差分（行は `nodes` から）
- learn の区間の描画（§6.11 `nodes` だけ）

kind（発言の種類）

- `user`：人の入力
- `talk`：エージェントの返答の本文
- `tool`：1ターン分の道具の呼び出しと結果をまとめた1件（呼び出しごとには分けない 結果は各 4KB で切る 全文は原ログ位置で参照）
- `return`：ワーカーの返却・Orca のメッセージ
- `note`：入口が足す注記（日付の変化・起動）

tool と return の取込は必須（2026-11-29 オーナー指示 AIDD-126）

- 実装中（AIDD-126 Pi・Claude Code・Codex の3形式 main へ未統合）
- 受け入れ条件：道具呼出と対応結果を1ターンごとに `tool` として保存し 各 4KB の上限を守る 明示的な委任・返却を `delegate`・`return` として保持し 再同期で重複させない
- 現状とのずれ：§3.1

道具を1ターン1件にまとめる理由

- Hermes の計測（`conversation-tree-requirements.md` §8）で tool は 1,989 件 8,076KB user 125 件の約16倍
- 呼び出しごとに葉にすると件数と畳みの回数が約16倍になる
- Pi は毎回の入力が view だけになるので ターン内の道具の結果は view から失われる 1件にまとめて残す

### 6.3 葉と親の行

**葉はモデルを呼ばない 親は畳むときに1回だけ要約する この要約が唯一の要約（view と learn が共用）**

葉 node(0,i)

- 本文が 512B 以内：原文（改行は空白）
- 512B 超：決定的な抜粋（先頭 約 400B＋「…」＋バイト数） 推奨案
- 葉の要約は既定で作らない（必要なら設定で `talk` だけ要約）

親 node(l,i)

- 子2行の連結が 512B 以内：連結（モデルなし）
- 超える：要約を1回作る 入力は l=1 なら子2件の本文（各 16KB で切る） l≥2 なら子2行
- 512B を超えた要約は短くするよう最大3回やり直し 収まらなければ最短のものを 512B で切る
- 作った行は書き換えない（同じ範囲の行が時点で変わらない）

葉を要約しない理由

- 費用の大半は長い葉（道具の結果）の要約 抜粋でも `zoom(id,1)` で全文へ進める
- 葉の要約を省くと 1件あたりの呼び出しは畳みの1回だけ

### 6.4 view と畳み

**新しい発言は1行足すだけ 予算の上限を超えたら due の大きい兄弟から下限まで畳む**

手順（log ごと）

1. 新しい葉の行を末尾へ足す
2. 大きさが上限以下なら終わり
3. 隣り合う同じ大きさの兄弟（i が偶数と i+1）を候補にする
4. due = (T − last) / 2^l（last は兄弟の最後の発言） 大きい順 同点は古い方
5. 下限以下になるまで候補を親1行へ置き換える（置き換えた後の行で再計算）
6. 要約がまだない親は `fold_queue` へ入れ その場は暫定行（子2行の先頭を各 約 240B つないで「未要約」と付す）で描く
7. 要約ができたら暫定行を本物へ替える（範囲は同じ 行だけ変わる）

描画

```text
<memory log="orch:global" T=7340 bytes=91234>
0+1024|…
1024+512|…
7339+1|…
</memory>
```

- 1行 `id+n|text` 日付は出さない（`memory_date` で引く）
- 先頭に log・件数 T・大きさ
- 入口はモデルを待たない（暫定行で予算内に収める）

前もって作らないことの効果（2026-11-29 の DB で見積もり）

- 今は兄弟がそろうたびに親を作るので 予算内でも要約待ちが 268 件積もる
- v2 は `main` 682 件（行の平均 約 150〜280B の計測から 全葉の view 約 170KB と推定）なら 1 回の畳みで約 64KB へ
- 長期の呼び出し回数は「発言1件につき畳み約1回」 費用は §6.7

### 6.5 view の予算

**Pi は OptChat と同じ 64〜128KB Claude Code・Codex は 32〜64KB（推奨案）**

| 入口 | 上限 | 下限 | 根拠 |
| --- | --- | --- | --- |
| Pi（毎回差し替え） | 128KB | 64KB | 入力は毎回 view＋今の実行だけ 作者の設計値（§4.4） 日本語 128KB は約 43,000 文字（UTF-8 3B/字） 200K トークンの窓に対し view は約 2〜3 割（トークン換算は推定 要計測） |
| Claude Code・Codex（履歴が積まれる） | 64KB | 32KB | view は会話の先頭に1回入り 以降のターンが積まれる 圧縮の後は MCP の `memory_view` で読み直すので Claude Code の MCP 出力の既定の上限 25,000 トークン（`MAX_MCP_OUTPUT_TOKENS` 要確認）に 64KB（日本語 約 21,000 字）が収まる |
| 他セッションの view（道具で読む） | 16KB | 8KB | 調べ物の入口 細部は zoom で開く 1 回の道具の出力に軽く収まる 畳みの要約が多く要るので未要約の暫定行が増える |
| Claude Code の hook 出力 | 9,000 文字 | — | 10,000 文字の上限（§4.3）から 枠の文と余白を引いた値 |
| Codex の hook 出力 | 64KB（`additionalContextLimit` 24,000 トークン） | — | 既定 2,500 トークンでは view が入らない ハンドラーごとに上げる（§4.2 要検証） |

- 予算は log ではなく入口ごとに持つ 同じ木から予算違いの view を作る
- 予算を下げるほど高い段の要約が要る 他セッションの view は暫定行を許す
- 数値は `[memory.view]` で変えられるようにする

### 6.6 入口（毎ターンの見え方）

**Pi は毎回差し替え Claude Code・Codex は起動・再開・圧縮で全体 毎ターンは差分**

入口の付け方（確定 AIDD-114 実装済み）

- 起動の引数では渡さない オーケストレーターの作業フォルダにプロジェクト単位の設定を置く
  - 全体用：`~/.cos`
  - プロジェクト用：`~/.cos/projects/<slug>`
- 置く設定（`src/cos_orchestrator/start.py:323-384`・`src/cos_memory/hook_install.py:41-46`）
  - Claude Code：hook は `.claude/settings.local.json` MCP は `.mcp.json`
  - Pi：拡張は `.pi/settings.json` MCP は `.pi/mcp.json`
  - Codex：`.codex/hooks.json`・`.codex/config.toml` 信頼を確認できるまで旧入口（起動の指示）を使う（`start.py:350-361`）
- 個人設定（`~/.claude`・`~/.pi/agent`・`~/.codex`）は変えない
- 初回は作業フォルダの信頼と `cos-memory` MCP サーバーの承認を案内する（`start.py:171-182` `:312-321`）
- Orca の起動・会話 ID・返却は従来どおり（Orca が任意の起動引数を受けないため この方式に変更 AIDD-114 の状態の履歴）
- 実機の hook・エージェントでの動作は未検証（AIDD-114 の結果）

共通

- 入口は `python3 -m cos_memory.chat.entry --hook --agent <a> --entry-role <global|project|worker> --memory-scope <full|project> [--memory-project <id>]` を呼ぶ（`start.py:341-344` `:369-372`）
- このコマンドが 取込（錠を取る モデルなし）→ view の描画 → 出力 を1回で行う
- 範囲は開いたフォルダで決まる（§6.8）

Pi（拡張機能 `src/cos_memory/chat/cos-memory.ts` を作業フォルダの `.pi/settings.json` から読む 利用者の Pi 設定は変えない）

- `before_agent_start`：記憶の規則（§7.3）を system prompt の節へ入れ 実行の始めに view を1回作る
- `context`：返す会話 = [view の1メッセージ] ＋ [今の実行の発言（最後の user 以降）]
- 実行中に今の実行の大きさが窓の 30% を超えたら 今の実行を取り込んで view を作り直し 今の実行を切り詰める（pi-optchat と同じ考え方 推奨案）
- `session_before_compact`：圧縮を止める（入力は view で上限が決まる）
- `agent_settled`：取込を呼ぶ（次の実行の前にも取込むので 失敗しても欠けない）

Claude Code（作業フォルダの `.claude/settings.local.json`・`.mcp.json` 起動時の `--settings`・`--mcp-config` は使わない 利用者の設定は変えない）

- 起動：起動の指示（launch text）に view（64KB）を入れる hook の 10,000 文字の上限を受けない
- SessionStart `resume`・`compact`・`clear`：新しい発言の差分（9,000 文字まで）と「`memory_view` を呼んで view を読み直す」の1文
- UserPromptSubmit：前回渡した後に増えた他セッション由来の行（ワーカーの返却など）だけ 9,000 文字まで 超えたら件数と `memory_view` の指示
- PreCompact：圧縮の要約に「直近の view の log と T を残す」指示を出す

Codex（作業フォルダの `.codex/hooks.json`・`.codex/config.toml` 信頼を確認できるまで旧入口 `-c` での追加は使わない）

- SessionStart `startup`・`resume`・`compact`・`clear`：view（64KB `additionalContextLimit` を上げる）
- UserPromptSubmit：Claude Code と同じ差分
- hook の信頼：初回に利用者が `/hooks` で確認する（ハッシュが変わると止まる §4.2） `cos setup` の案内に入れる

Hermes

- 取込だけ（読み取り専用の入力元） 毎ターンの入口は作らない（Hermes は今のオーケストレーターの既定ではない `~/.cos/config.toml` `[default] agent = "pi"`）

### 6.6.1 役割ごとに渡す中身

**`~/.cos/config.toml` の `[memory_entry.<役割>]` で役割ごとに渡す中身を選ぶ（確定 AIDD-118 実装済み）**

既定（`src/cos_memory/entry_policy.py:9-13`・`src/cos_orchestrator/home/config.example.toml:37-56`）

| 役割 | view | 地図 | 差分 |
| --- | --- | --- | --- |
| 全体用（`global`） | オン | オン | オン |
| プロジェクト用（`project`） | オン | オン | オン |
| 作業エージェント（`worker`） | オン | オフ | オフ |

- view：起動・再開・圧縮後の会話の view
- 地図：範囲内の最近のセッションの一覧 最大20件（`map_limit` 0〜20 0 で地図なし `entry_policy.py:28-30`） ファイルにしない
- 差分：毎ターンの新着分
- 各値は `true`・`false` で切り替える 不正な値は読込で拒否（`entry_policy.py:16-32`）

経路の使い分け

- ルール：`AGENTS.md`
- その時々の中身（view・地図・差分）：起動時の hook
- Codex・Hermes：hook を使わないときは起動時のプロンプトで代替（`src/cos_orchestrator/start.py:124-168`）
- 詳細：MCP の道具（§7）

実機での動作は未検証（AIDD-118 の結果 合成イベントと一時 HOME で確認）

### 6.7 要約の費用と順番

**呼び出しは畳みの親1つにつき1回 サブスクリプション内の既存の実行役で 日次の上限内**

見積もり（推奨案の前提 実測で置き換える）

- 1日に 1 オーケストレーターで約 100 件（user・talk・tool・return） 行の平均 約 250B → 1日 約 25KB
- 長期では1件につき畳み約1回 l=1 は入力 約 4,000 トークン l≥2 は約 600 トークン（規則の文を含む）
- 1日 100 件なら 約 15 万〜20 万トークン（l=1 が約半分の前提）
- 他のセッション（Manager・ワーカー）は view を読まれたときだけ畳む

順番（`fold_queue` の優先度）

1. 稼働中のセッション自身の view（予算を守るため）
2. 道具で読まれた他セッションの view・zoom
3. learn の区間を 4,000 字で描くための畳み（§6.11）
4. それ以外は作らない

上限（2026-11-29 オーナー決定）

- 要約の日次上限は 200,000 トークン learn の日次上限（200,000 トークン）とは別枠
- learn のための畳み（優先度3）も要約の枠で数える learn の枠は判定・公開の呼び出しだけ
- 上限に達したら要約を止め 暫定行で描く 翌日に再開

### 6.8 範囲

**全体用は全セッション プロジェクト用はその project のセッションだけ**

範囲の決め方（確定）

- オーケストレーター：開いたフォルダで決まる
  - `~/.cos`：全体用（`full`）
  - `~/.cos/projects/<slug>`：プロジェクト用（`project`）
  - 根拠：`src/cos_orchestrator/start.py:331` 入口と MCP へ `--memory-scope` で渡す（`start.py:333-335` `:341-344`）
- 作業エージェント：`~/.cos/memory.toml` の `[access] mode`（`registered` か `full` 既定 `registered` `src/cos_memory/config.py:297-300`）
  - この端末は `full`（2026-11-30 `~/.cos/memory.toml` を読んで確認）

セッションの project の決め方

- 原ログの cwd と登録 project のパスで決める（既存の project 解決 `cos_memory.project_access` を使う）
- cwd・title・project を正しい列へ保存し 誤保存は再同期で修復（AIDD-121 DONE `4846f49`）
- 登録パスの外の worktree（Orca の子 worktree など）：git common-dir が登録 project のルートと一致し 一意に決まるときだけその project（AIDD-124 `01cdedb`・`src/cos_memory/chat/ingest.py:249-301`） 名前やパスの一部は根拠にしない
- cwd の根拠が無い会話（Hermes を含む）は project を付けない（`ingest.py:272-273` `:326`）
- 全体用のオーケストレーター：自分の log の view＋全 log を道具で読める
- プロジェクト用のオーケストレーター：自分の log の view＋その project の log だけ
- Manager・ワーカー：自分の log の view＋同じ project の log
- project が決まらない log は全体用だけが読める
- id は log ごと 道具は必ず log を受ける（他プロジェクトの id と取り違えない index.md 廃止の理由）

### 6.9 ログ間の参照

**木はセッションごとに独立のまま 委任・返却の葉と委任先のログを両向きの参照でつなぐ（2026-11-29 オーナー承認）**

参照の形

- 向き：オーケストレーターの `delegate`・`return` の葉 →（委任先ワーカーの log_id）
- 逆向き：ワーカーの log → 起動元の log と葉 同じ `refs` の行を参照先の log_id で引く（索引を張る 別の表は作らない）
- 1つの葉が複数の log を指してよい（再開・並列の委任）

決め方（自動 モデルなし）

1. `cos delegate` の起動記録を読む：Orca の session id・Task Workspace（`src/cos_orchestrator/delegate.py:200-201` `record_launch(workspace, session_id, agent)`）
2. 取り込んだセッションの識別（Orca の session id・cwd＝Task Workspace・開始時刻）と照合して log_id を決める
3. 起動記録と委任の葉は 同じ Task Workspace・起動時刻の近い delegate の葉で対応づける
4. 返却（`return`）の葉は 送り主の Orca の session id から同じ log へつなぐ
5. 決められない参照は `unlinked`（候補の Task Workspace と session id を残す） 次の取込で再判定する

道具での移り方

- `memory_zoom(log,id,1)` で葉を開くと 参照先の log_id と状態（リンク済み・未リンク）を返す
- `memory_view(log=<参照先>)` で参照先の view へ移る
- `memory_logs` の各 log に起動元（log と葉の id）を出す ワーカーの log からは起動元へ `memory_zoom(<起動元 log>, id, 1)` で戻る
- 範囲（§6.8）は参照でも変わらない 範囲外の参照先は「範囲外」

### 6.10 知識との関係

- 知識の表は変えない（同じ `cos.sqlite3` の別の表） 木へ知識本文を入れない
- 知識の出どころ＝木の位置 `knowledge_origins` の `digest_id` を (log_id, 区間の先頭 i, 末尾 i) に替え 同じ内容を葉の `refs`（知識 ID と版）にも持つ
- 知識からの戻り（旧 `ct origin`）は `memory_origin(knowledge_id)` → log と i
- 知識の検索は既存の `knowledge` の道具のまま

### 6.11 learn の入力

**learn は木の枝を 4,000 字で描いたものを読む 区間の区切りは今のまま（2026-11-29 オーナー決定）**

今

- 取込がセッションを区間に分け（`compress/digest.py` の区切りと triage）区間ごとに機械的な digest（`MAX_DIGEST_CHARS = 4000`）を `digests` へ保存し learn が読む（`learn.py:233-243`）

v2

1. 区間の境目は今の区切りの規則のまま（triage の判定も同じ） 境目を log の連番 [a, b] で表す
2. [a, b] を葉から並べ 区間の中だけで §6.4 と同じ due の順に畳み 4,000 字以下にする（区間の外へはみ出す親は使わない）
3. 足りない要約は `fold_queue` へ優先度3で積み 揃ったら learn の job を出す（暫定行のまま learn へ渡さない）
4. learn へ渡す入力 = log・[a, b]・描いた行（`id+n|text`）
5. 公開した知識の出どころ = (log_id, a, b)（§6.10）

廃止

- `digests` の表・`compress/digest.py` の digest の生成（区切りと triage の関数は残す）
- `review_jobs.digest_id` は (log_id, a, b) の区間 ID に替える

効果

- 要約が1系統になり 同じ区間を2度要約しない
- learn が見た文と view の行が同じなので 知識から `memory_zoom` で根拠へ戻れる

## 7. 道具（MCP サーバー `cos-memory`）

**たどる手段は次の道具だけ 起動は `cos-memory mcp`（標準入出力 読み取り専用）**

| 道具 | 引数 | 返すもの |
| --- | --- | --- |
| `memory_view` | `log?`（既定は自分）・`budget?` | その log の view（§6.4 の形式） |
| `memory_zoom` | `log`・`id`・`n` | n>1：子2行（`id+n/2` 2つ） n=1：発言の全文（25,000 字ごとのページ `page?`）と参照（知識・log 先の log_id と状態 §6.9） |
| `memory_date` | `log`・`id` | 発言 id の日時（ISO 8601 現地時刻） |
| `memory_logs` | `query?`・`project?`・`agent?`・`since?`・`limit?` | 範囲内の log の一覧（log・agent・project・題名・期間・T・最新の1行・起動元の log と葉） |
| `memory_search` | `query`・`log?`・`limit?` | 全文検索の一致（log・id・日時・抜粋） 新しい順 |
| `memory_origin` | `knowledge_id`・`version?` | 出所の log と id |

- 範囲外の log は「範囲外」で返す（§6.8）
- zoom で開いた親に要約がなければ暫定行を返し `fold_queue` へ優先度2で積む
- 道具は md・ファイルのパスを返さない

### 7.1 Codex・Claude Code・Pi の名前

- Claude Code・Pi・Codex とも `mcp__cos-memory__memory_zoom` の形（Pi は `-` を `_` へ置換 `docs/mcp.md:77`）
- 規則の文では短い名前（`memory_zoom`）で書く

### 7.2 記憶の道具

- `memory_zoom`：セッション内のノードを開く
- `memory_search`：発言の本文を検索
- `memory_logs`：対象範囲内のセッションを列挙
- `memory_date`：発言の日時を取得

## 8. 取込

**原ログを読み取り専用で読み 属性を `messages` へ 秘匿化した本文を `message_bodies` へ足す**

| 入力元 | 場所 | 単位 | 今 |
| --- | --- | --- | --- |
| Pi | `~/.pi/agent/sessions/<cwd を変換した名前>/*.jsonl`（この端末で確認） | 1セッション 1 log | 未取込（AIDD-094 未着手）・`conversation/pi_jsonl.py` は会話木用の明示登録だけ |
| Claude Code | `~/.claude/projects/**.jsonl` | 1セッション 1 log | 知識用の ingest 156 |
| Codex | `~/.codex/sessions/**.jsonl` | 1セッション 1 log | 知識用の ingest 63 |
| Hermes | `~/.hermes/state.db` | 1セッション 1 log | 会話木 `main` 682（取り込まない） |

- オーケストレーターのセッションは `cos start` が log_id へ登録する（今の `claude-sessions.json`・`ct pi register` を置き換え）
- 秘匿化は既存の `redact.key` と秘匿化をそのまま使う（`AGENTS.md` 維持の項）
- 取込は冪等 原ログの位置と識別情報で重複を除く
- 自動：入口の呼び出しごと＋毎日1回（既存の launchd の learn の前）
  - 毎日1回：定期実行（`cos schedule run`）が控えの後 learn の前に `cos chat sync` を呼ぶ（AIDD-122 DONE `a99b8d4`・`src/cos_memory/cli.py:1530-1537`） 時間切れの未処理は次回に続ける（`e54325c`）
- 外部 worktree の会話と Hermes の project：§6.8
- Hermes の旧会話（`main` 682 件）は取り込まない（2026-11-29 オーナー決定 開発途中のため不要） 今後の Hermes のセッションは取り込む

## 9. 移行

**DB を `~/.cos/cos.sqlite3` 1つにまとめる 旧の会話木と digest は破棄 知識はそのまま移す 旧 DB は控えとして残す**

作り直せる範囲

| データ | 作り直し | 理由 |
| --- | --- | --- |
| 旧 `ct_*` の表すべて（`ct_items` 682＋4 ほか） | 破棄 | Hermes の旧会話は取り込まない（2026-11-29 オーナー決定） global の 4 件は Pi・Claude Code の原ログから取り込み直す |
| 旧 `ct_nodes` の要約 65・連結 138 | 捨てる | 行の作り方（葉の要約・親の作成時期）が変わる |
| `ct_work` 268 | 捨てる | 前もって作る方式の待ち |
| `ct_views`・index.md | 捨てる | 形式と範囲が変わる |
| `digests`・digest 由来の `review_jobs` | 破棄 | learn の入力を木へ替える（§6.11） 未処理の区間は取込で作り直す |
| `knowledge_origins` の digest 参照 | 変換 | 対応する digest の区間（セッション・先頭と末尾のイベント）を log と [a, b] へ写す 写せないものは出どころ「旧 digest」として ID だけ残す |
| Claude Code・Codex の既存の ingest | 原ログから可 | Claude Code の会話は既定で 30 日で消える（`cleanupPeriodDays` 要確認） 古い分は取り込めない場合あり |
| 知識・スキル・秘匿化の鍵・設定 | そのまま移す | 正本 |

手順（`cos setup` の移行の段 利用者の確認の後に実行）

1. 取込・launchd のジョブ・稼働中のオーケストレーターを止める（`cos status` で確認）
2. `~/.cos-memory` を丸ごと控える（`~/.cos-memory.bak-<日時>` へコピー SQLite は `.backup` で WAL を含めて写す）
3. `~/.cos` がリンクなら：リンク先の利用者のもの（`config.toml`・`AGENTS.local.md`・`local/`・`state/`・`projects/`）を一時のフォルダへコピー → リンクを外す → 普通のフォルダ（0700）を作る → 戻す → 共通ルールを原本から置く
4. `~/.cos-memory/companion.sqlite3` を `~/.cos/cos.sqlite3` へ写す（`.backup`）
5. `~/.cos-memory` の `config.toml` を `~/.cos/memory.toml` へ `redact.key`・`logs/`・`backups/`・`dashboard/`・`projection/` を `~/.cos/` へ移す（`redact.key` は 0600 を保つ）
6. `COS_MEMORY_HOME` を設定しているシェル・launchd の plist を `~/.cos` へ書き換える（launchd は再登録）
7. `cos.sqlite3` の schema を上げる：`ct_*`・`digests` と digest 由来の job を破棄 `knowledge_origins` を変換 ログ・木の表を作る
8. 全入力元を取り込む（Hermes の旧会話 `main` は除く）
9. `cos status`・`cos chat stats` で知識・スキルの件数と取込のセッション数を照合する
10. 旧 `~/.cos-memory` は残さない（手順2の控えだけ） 戻すときは控えを戻し リンクを張り直す

この端末での実施はチケットの完了後 オーナーの承認を得て行う（本書・チケットでは変更しない）

## 10. 既存の決定との食い違いとオーナー決定

| ID | 既存 | v2 | 扱い |
| --- | --- | --- | --- |
| GAP-01 | OD-03：原ログは複製しない | 秘匿化した本文を別の表に保存（M2-FR-16） | 決定済み（2026-11-29 Q1） |
| GAP-02 | CT-GAP-02：常時注入は index.md だけ | 毎ターン view（骨格 3） | 骨格で決定済み FR-32（常時注入を短く）は Claude Code・Codex の差分方式で両立 |
| GAP-03 | CT-GAP-04 A：木を1本 作業セッションへ渡さない | セッションごとの木 全セッションへ view | 主語の変更（2026-11-29）で決定済み |
| GAP-04 | 日次の上限 200,000 トークンを learn と共用 | 要約は別枠 200,000 トークン（§6.7） | 決定済み（2026-11-29 Q2） |
| GAP-05 | Hermes の `main` は管理役の会話 | 取り込まない ct_* は破棄 | 決定済み（2026-11-29 Q3） |
| GAP-06 | 知識 DB と会話木は別（CT-BD-01） learn は digest を読む | DB は1つ 要約は1系統 learn は木を読む | 決定済み（2026-11-29） |

決定済み（2026-11-29）

- Q1 本文の保存：保存する 本文は別の表（`message_bodies` hash で重複を除く FTS5 も本文の表に） view・畳み・一覧は本文を読まない
- Q2 要約の上限：learn と別に 200,000 トークン
- Q3 Hermes の旧会話：取り込まない 旧 `ct_*` は破棄

## 11. 廃止するもの

| 対象 | 置き換え |
| --- | --- |
| `cos-memory ct view/expand/search/ask/origin/index/build/sync/ingest/pi register` | `cos chat turn/sync/stats/mcp` と MCP の道具 |
| `src/cos_memory/conversation/*`（ct の実装） | `src/cos_memory/chat/*` |
| `ct_*` の表（`companion.sqlite3`） | `cos.sqlite3` のログ・木の表 |
| `companion.sqlite3`・`~/.cos-memory/` | `~/.cos/cos.sqlite3`・`~/.cos/` |
| 機械的な digest（`compress/digest.py` の生成・`digests` の表） | 区間を覆う木の枝（§6.11） |
| `~/.cos-memory/conversation/index.md` と `start.py` の index.md の貼り付け（`start.py:34-69`） | 起動の指示の view（Claude Code）と入口 |
| `claude-sessions.json`・`ct pi register` | `log_sources` への登録（`cos start`） |
| `~/.cos` のリンク | 普通のフォルダ |
| 会話木の要約待ち（`ct_work` の前もった親） | `fold_queue`（畳むときだけ） |

残すもの

- 知識の表・learn の判定と公開・skill・秘匿化・project の解決・launchd の日次実行
- 区間の区切りと triage の関数
- 会話木 v0.x の資料（経緯）

## 12. 検証方法

`AGENTS.md` の検証の範囲（単体テスト・Mock の E2E・定量の計測）に従う モデルの質は評価しない

開発中の検証（確定 2026-11-30 オーナー指示）

- 時刻を待たない（定期実行の時刻・日次上限の戻り）
- 実 DB を一時フォルダへ複製し 上限を上げた設定で小さく実行する

- 例：`cos learn --limit 2`（`--limit` は `src/cos_memory/cli.py:1696`）
- 実 DB と実設定は変えない
- 上限の設定：`[review] daily_token_budget`（既定 200,000 `src/cos_memory/config.py:351-353`）
- 複製先の指定：`COS_MEMORY_HOME` で上書きしたフォルダは旧ファイル名（`companion.sqlite3`・`config.toml`）で読む（`src/cos_memory/config.py:200-203`） 複製はその名前で置く

単体テスト（`tests/memory/test_chat_*.py`）

- 木：行の大きさ・短い発言の原文・連結・親の範囲
- view：被覆（0〜T−1 を欠落・重複なく）・予算・due の順・同点・暫定行・要約後の置き換え
- 取込：Pi・Claude Code・Codex・Hermes の匿名化した見本（`tests/memory/fixtures/`）・冪等・遅着
- 範囲：プロジェクト用から他 project の log が「範囲外」
- learn の入力：区間 [a, b] の描画が 4,000 字以内で区間を覆う 知識の出どころが (log, a, b)
- 道具：MCP の各道具を標準入出力で呼ぶ（偽のクライアント）

Mock の E2E

- 偽の要約役で 1,000 件を取込 → view が 64〜128KB → 要約の呼び出し回数を記録
- Pi 拡張：Pi の `context` に渡す偽のイベントで 返した列の先頭が view
- hook：Claude Code・Codex の hook の JSON を偽の入力で呼び 出力が上限以内

計測（定量）

- 入口の時間（取込＋描画）
- 1日分の要約の呼び出し回数とトークン
- view の大きさの推移

## 13. AIDD チケット案

**所有ファイルが重ならない6件 1→（2・3・4 並列）→（5・6 並列）**

| 案 | 題名（利用者の操作） | 所有ファイル | 依存 |
| --- | --- | --- | --- |
| M2-1 | `cos chat sync` で Pi・Claude Code・Codex・Hermes の全セッションが log として入る | `src/cos_memory/chat/{store,ingest,sources,links}.py`・`tests/memory/test_chat_ingest.py`・fixtures | なし（Pi の取込を含む AIDD-094 を吸収） |
| M2-2 | `cos chat view` で予算内の view が出て 畳むときだけ要約が作られる | `src/cos_memory/chat/{tree,view,fold}.py`・`tests/memory/test_chat_view.py` | M2-1 の store |
| M2-3 | MCP の道具でセッションをまたいで view・zoom・date・検索ができる | `src/cos_memory/chat/mcp.py`・`tests/memory/test_chat_mcp.py` | M2-1 |
| M2-4 | Pi・Claude Code・Codex のオーケストレーターが毎ターン view を受け取る | `src/cos_memory/chat/entry.py`・`.cos/pi/cos-memory.ts`・`src/cos_orchestrator/start.py`・`tests/orchestrator/test_memory_entry.py` | M2-2・M2-3 の CLI 契約 |
| M2-5 | `cos setup` で `~/.cos` が普通のフォルダになり DB が `~/.cos/cos.sqlite3` 1つになる | `src/cos_command/setup.py`・`src/cos_memory/config.py`・`src/cos_memory/migrate.py`・旧 `conversation/` の削除・文書 | M2-1〜4 |
| M2-6 | `cos-memory learn` が木の枝（4,000 字）を読み 知識の出どころが木の位置になる | `src/cos_memory/learn.py`・`src/cos_memory/compress/digest.py`・`src/cos_memory/store/{digests,review_jobs,knowledge}.py`・`src/cos_memory/chat/segment.py`・`tests/memory/test_chat_learn.py` | M2-1・M2-2（M2-5 と並列 schema の変更は M2-5 の migrate へ渡す） |

受け入れ条件（各3つまで コマンドで判定）

M2-1

1. `PYTHONPATH=src python3 -m unittest tests.memory.test_chat_ingest` が成功（4 種の見本でセッション数・件数・冪等 委任の見本で delegate の葉 ⇔ ワーカーの log の参照が両向きに付き 対応の無い見本は `unlinked`）
2. 同テストの秘匿化と本文の確認が成功（見本の秘密の文字列が `message_bodies` にない 同じ本文は1行 原ログを消しても本文が残る）
3. `./check.sh` が成功

M2-2

1. `PYTHONPATH=src python3 -m unittest tests.memory.test_chat_view` が成功（被覆・予算・due の順）
2. 同テストで 予算内の間 偽の要約役の呼び出しが 0 回 1,000 件で view が 64〜128KB `message_bodies` を読めなくしても畳みと描画が成功
3. `./check.sh` が成功

M2-3

1. `PYTHONPATH=src python3 -m unittest tests.memory.test_chat_mcp` が成功（6 道具を偽のクライアントで呼ぶ delegate の葉の zoom から参照先の log_id が返り その log の view が引ける）
2. 同テストで プロジェクト用の範囲から他 project の log が「範囲外」
3. `./check.sh` が成功

M2-4

1. `PYTHONPATH=src python3 -m unittest tests.orchestrator.test_memory_entry` が成功（Claude Code・Codex の hook の出力が上限以内 起動の指示に index.md がない）
2. Pi 拡張の偽のイベントのテスト（`node --test` か Python からの呼び出し 実装で確定）が成功
3. `./check.sh` が成功

M2-5

1. `PYTHONPATH=src python3 -m unittest tests.orchestrator.test_memory_migration` が成功（一時の HOME でリンクの `~/.cos` と `~/.cos-memory` を移し 利用者のもの・知識の件数を保持）
2. `grep -rn "index.md\|\.cos-memory\|companion.sqlite3" src/` の該当が移行の互換処理だけ
3. `./check.sh` が成功

M2-6

1. `PYTHONPATH=src python3 -m unittest tests.memory.test_chat_learn` が成功（区間の描画が 4,000 字以内で [a, b] を覆う 偽の learn で公開した知識の出どころが (log, a, b)）
2. 同テストで 要約の呼び出しが畳みの経路だけ（digest の生成が呼ばれない）
3. `./check.sh` が成功

並列の注意

- M2-2・M2-3・M2-4 は `chat/store.py` を読むだけ 表の変更は M2-1 の担当へ戻す
- M2-4 の `start.py` と M2-5 の `setup.py` は別ファイル
- M2-5 と M2-6：schema の変更（`digests` の破棄・`knowledge_origins` の変換）は M2-5 の `migrate.py` が持つ M2-6 は新しい列を使う側だけ

## 14. 参考

- OptChat（UniiChat）gist `3c190e0`：https://gist.github.com/VictorTaelin/91837951a5ce5b38f341ec1ba1df6449/3c190e06f34aba0c69f49042c526093269604935
- pi-optchat `c1c4cac`：https://github.com/jonaslsaa/pi-optchat/tree/c1c4cac95bf971577638e4dbd73797363bc5e815（`README.md`・`docs/connected-windows.md`・`src/index.ts`・`src/core/memory.ts`・`src/core/compactor.ts`）
- Pi 1.6.0：`@earendil-works/pi-coding-agent/docs/extensions.md`・`docs/mcp.md`・`dist/core/extensions/types.d.ts`
- Codex hooks：https://learn.chatgpt.com/docs/hooks（codex-cli 0.170.0）
- Claude Code hooks：https://code.claude.com/docs/en/hooks（2.1.311）
- 旧資料：`docs/memory/conversation-tree-{requirements,basic-design,detailed-design}.md`

## 15. 未検証

- 日本語の bytes とトークンの換算（§6.5 は 1 字 ≈ 1 トークンの推定）
- Codex の MCP の出力の上限・hook の信頼の手順（`-c` での追加は作業フォルダの設定へ替えたので使わない §6.6）
- 作業フォルダの設定での実機の hook・エージェントの動作（AIDD-114・118 は合成環境だけで確認）
- 移行後の定期 learn（07:00）の結果（AIDD-115）
- Claude Code の `MAX_MCP_OUTPUT_TOKENS` の既定値と `cleanupPeriodDays` の既定値（記憶による 文書で未確認）
- pi-optchat の行番号（記号名だけで参照）
- §6.7 の費用は前提つきの見積もり 実測で置き換える
