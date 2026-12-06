# COS Memory 基本設計

> **文書ID**：AC-BD-001  
> **版**：v2.2  
> **更新日**：2026-12-01  
> **位置づけ**：現行の要件と 8 コア実装を結ぶ基本設計（未検証事項を実装確認済みとは扱わない）  
> **上位文書**：[要件定義](requirements-v1.3.md) 最新のオーナー決定は古い記述に優先  
> **関連文書**：[Memory v2 の要件と設計](../orchestrator/memory-v2.md)・[詳細設計](detailed-design-v1.0.md)・[設計根拠](design-rationale-v1.3.md)

## 目的と対象

**会話を後からたどり 再利用できる知識を次のセッションへ渡す**

- 管理役を経由しない会話も対象
- 許可されたプロジェクトの会話から事実・判断・再利用できる手順を整理
- 学習不要の場合は知識を作らず終了
- 公開済みの知識は保持し オーナーの指示で取り消し
- Hermes は入力元になり得るが実行時依存にしない コード・プロンプトのコピーや機械的移植はしない

## 構成とデータの正本

**外部ログを一次資料とし 会話と知識を `~/.cos/cos.sqlite3` に分けて保持**

| 対象 | 役割 |
| --- | --- |
| エージェントの原ログ | 外部の一次資料 読み取り元を COS Memory が管理しない |
| 会話ログ | セッションごとの発言・出所・project・ログ間参照 |
| 本文 | 秘匿化した本文を属性や木と別の表に保存 原ログがなくても保存済み本文を参照 |
| 二分木と view | 会話を予算内でたどるための行と要約 本文の代替正本ではない |
| 知識と由来 | 公開済み知識・版・出所・取り消しの記録 会話本文とは別に保持 |
| 設定原本 | `~/.cos/memory.toml`（許可プロジェクト・ソース・予算） |

- `COS_HOME`（既定 `~/.cos/`）に `config.toml`、`memory.toml`、`cos.sqlite3`、`redact.key`、`lock`、`backups/`、`logs/`、`state/` のみを置く
- 旧 `~/.cos-memory` と `AI_COMPANION_HOME` フォールバック・自動移行経路は廃止する
- DB（`cos.sqlite3`）と `redact.key` は Memory コマンド（`cos chat sync`、`cos learn`、`cos knowledge`、`cos backup`）の初回実行時に欠落していれば自動初期化する
- オーケストレーターの作業場所（`~/COS/`・`~/COS/projects/<slug>/`）と設定・DB 格納場所（`~/.cos/`）は分離する
- project 登録解除後も保存済みの会話と知識を保持する

## 機能と流れ

### 会話の取込（`cos chat sync`）

**`cos chat sync` が各形式を正規化し 再同期時の重複を抑える**

- 入力元：Codex・Claude Code・Pi のログと設定された Hermes DB
- session ID ごとにログを分け 発言の属性と秘匿化した本文を保存
- tool 呼出と結果はターン単位にまとめ 明示的な委任・返却も扱う
- 委任先の対応が一意に決まらない場合は未結合のまま保持
- 処理予算は概ね2秒 入力全体の読込・解析を含む厳密な実時間上限ではなく 残りは次回に回す
- project は cwd と `~/.cos/memory.toml` の `[[projects]]` から解決 登録外 worktree は git common-dir が一意に一致する場合に対応付け
- 各形式の実ログは未検証 合成データによる確認の範囲

### view と要約（`cos chat view`）

**会話全体を二分木の行で覆い 必要な兄弟だけを畳む**

- 葉は発言 親は同じ大きさの隣接する2つの範囲
- 短い行は連結し 予算を超える view で必要な場合に要約を作成
- `cos chat view <log>` の既定予算は 65,536 UTF-8 bytes
- 要約役が使えない場合や予算不足・失敗時は未要約の暫定行を表示
- 要約の日次枠は learn と別の 200,000 トークン 予約と実使用量を記録 単一呼出の実使用量は事後に枠を超える可能性あり
- ローカル Apple FM の使用量はサブスクリプション枠とは別に記録

### 学習と知識（`cos learn`・`cos knowledge`）

**会話木の枝から学習入力を作り project の知識を公開**

1. 増分取込と選別で学習対象の木の枝を選択
2. 木の枝を最大4,000文字で描画 要約が不足する場合は処理を保留（旧 digest フォールバックは廃止）
3. 実行役が知識候補または学習なしを返し 検証を通った project の memory を承認待ちなしで公開
4. 知識の版・実行役・モデル・根拠（ログと区間）を記録し 一覧や参照に使う
5. 重複候補を抑え 日次枠（200,000 トークン）到達時は停止して後から再開

- `cos knowledge list | search | add | revoke` を提供（取り消しはオーナーの指示による理由付き操作 `reject` と `rollback`/`history` 分岐は非公開）
- 自動 learn は global 知識を作らない

## 利用境界と設定

**対象範囲と入口を分け 既存の利用者データとルールを保護**

- project scope：同じ project のログを参照
- cwd project scope（`scope_mcp --scope cwd`）：実行時 `cwd` から `memory.toml` の `[[projects]]`（path 最長一致 → git common-dir 一意一致）で一意に決まった project だけを参照し、未一致・曖昧時は `access.mode = "full"` でも広げず空範囲（fail-closed）とする
- full scope：project 未確定を含む全ログを参照
- scope はオーケストレーターの作業場所、`cos hook` の `cwd` 解決、または `~/.cos/memory.toml` のアクセス設定で決まる
- 秘匿化・project 分離・取り消しの実装は維持 安全境界やモデル品質の評価はオーナー方針で対象外
- モデル利用はサブスクリプション内に限定 従量課金は不可 手動または毎日1回の自動実行を許可
- Hermes は取込元として対応 learn の実行役としては未対応

### 読込入口と MCP（`cos chat mcp`・`cos hook`）

- `cos chat mcp --log <log ID>`：標準入出力の MCP サーバー
- 道具：`memory_view`・`memory_zoom`・`memory_date`・`memory_logs`・`memory_search`・`memory_origin`
- MCP の view は要約 Provider を呼ばず 保存済みの行や暫定行を使用
- MCP サーバーの起動・`initialize`・`tools/list` は書き手のロックを取らない（ロック外は WAL かつ現行 schema の確認だけ DB の作成・移行・WAL への切替時のみ取得） 道具の呼出しはロックを最大 10 秒待ち 取れなければ道具のエラーを返して接続を保つ（同時の `cos chat sync` やエージェントの再起動で切断しない）
- `cos hook`：`claude`・`codex`・`pi` 向けに会話入口と `cos-memory` MCP（既定は `cwd` 解決 project scope・fail-closed・`worker` 役割）の最小フックを導入・状態確認・削除する（個人設定の変更は明示的な `cos hook install | uninstall` 実行時のみ。`cos start` 作業場所設定がある場合は二重注入を抑止し、`delta=off` の `UserPromptSubmit` では不要な `chat sync` を行わない。旧 `hook context` や `cos launch`・`cos start codex` は廃止）
- 既存の `AGENTS.md`・`CLAUDE.md` や個人設定を無断で書き換えない

### 定期実行とバックアップ（`cos schedule`・`cos backup`）

- macOS の `cos schedule install` は launchd に毎日の実行を登録（`cos backup` → `cos chat sync` → `cos learn`）
- バックアップに失敗した場合は `learn` を実行しない
- `cos backup` は `~/.cos/cos.sqlite3` の安全なバックアップを `~/.cos/backups/` に作成する
- 復帰後の launchd 実行と実環境での定期処理は未検証

## 整理済み事項と未確定事項

- 旧経路（`cos init`・`cos ct`・`discover`/`ingest`/`run`/`triage`/`replay`/`skills setup`/`start codex`/`migration_v2`/`~/.cos-memory` フォールバック・`judge-reject`・`knowledge rollback/history`・`hook context`）は整理・削除済み
- 会話木の更新を起動のたびに行うか 開き直し時だけにするかは未決定
- 実ログ形式・hook・MCP の実エージェント動作・実環境での launchd 実行は未検証
