# P0 実機確認の結果（herdr・ログ形式）

> **版**：v0.2（調査結果 レビュー指摘 R-01〜R-09 を反映 再レビュー済み）  
> **作成日**：2026-11-19  
> **チケット**：`.aidd/tickets/AIDD-005.md`  
> **対象**：詳細設計 §15 の OD-02・OD-03・DD-03・DD-04 と 匿名化サンプルの方針（§13.1）  
> **上位文書**：`docs/memory/detailed-design-v1.0.md` §3・§7・§13・§15 / `docs/memory/basic-design-v1.0.md` §10.1  
> **表記**：「確認済み」は 2026-11-19 に開発機（macOS）で実行して確認した事実 「推定」は確認済みの事実から読み取った仮説 「未確認」は未実施または手段がない確認  
> **記載の制限**：ログと画面の本文は記載しない 記録はキー名・種別名・件数・型・列挙値だけ ホームのパスは `~` に置換

---

## 1. 結論

**herdr は状態の合図に使える 統合未導入の機では `agent list`・`get` にセッション ID が出ない（0/4） 導入後と events での出方は未確認 両ログとも ID と cwd を持つ 詳細設計 §7.2 の変換表は修正が必要 Pi は未確認**

確認済み

- OD-02：スキーマ（protocol 22・schema_version 1）からイベント 26 種・購読 27 種・リクエスト 102 種を取得
- OD-02：受動観測 420 秒でイベント 4 種が実発火（§3.3）
- OD-02：`herdr agent list`・`get` は `cwd` を返す セッション ID は統合未導入の機では出ない（`agent list`・`get` は 0/4 `pane_updated` の `pane` は 0/169）導入後の出方は未確認
- OD-03：Claude Code の記録種別は 21 種（設計は 10 種） Codex は 18 種（設計は 15 種）
- OD-03：終了コードの持ち方は両者で異なる Codex は `event_msg/item_completed` の `payload.item.exit_code` Claude Code は数値なし
- DD-03：Codex のファイル名末尾の ID はレコード内のセッション ID と一致（1 ファイル） Claude Code も一致（5/5）
- DD-04：Claude Code はスキル利用の記録が 3 経路（slash コマンド起点の 4 経路目は推定） Codex は明示的な記録なし
- 匿名化サンプル：許可リスト方式（既定は置換）で作り方を確定 13 ファイル（Claude Code 12・Codex 1）の試作で 構造の一致・許可リスト外の文字列の残存 0・拒否リスト語の残存 0・元の UUID と ID の残存 0 を確認 完全な非残存の保証ではなく 人の目視を併用する（§7）

未確認

- Pi のすべて（herdr の版・ログ・Python・SQLite・FTS5）：オーナーの環境操作が必要
- ログ形式の網羅性：観測した種別であり網羅ではない（Codex は約 9 分間・1 ファイル・1 版 Claude Code は 2 日分・同一オーナーの 3 プロジェクト）
- `pane_exited`・`pane_closed` の実発火 プラグインの event hook の実発火
- herdr 統合を導入した後の `agent_session` の中身

詳細設計への反映事項は §8 に集約

---

## 2. 調査の環境と標本

**Codex の標本は 1 ファイルで依頼の 5〜10 ファイルに届かない Claude Code は 12 ファイル**

| 項目 | 内容 |
|---|---|
| 実施日・機器 | 2026-11-19 開発機（macOS） |
| herdr | 0.9.5（`/opt/homebrew/bin/herdr`）stable・protocol 22・サーバ稼働中 |
| Codex | codex-cli 0.169.0（調査時の版 現在の最新は 0.170.0 `~/.codex/version.json` の `latest_version`） |
| Claude Code | 2.1.311（コマンド） ログ内の `version` は 2.1.311・2.1.325・2.1.326 |
| 観測期間 | Claude Code：JST 2026-11-18 00:24 から 2026-11-19 00:23（暦日 2 日分）の 12 ファイル 同一オーナーの 3 プロジェクト Codex：JST 2026-11-18 23:12 から 23:21（約 9 分）の 1 ファイル |
| 網羅性 | 観測した種別とキーであり網羅ではない 追加の標本（別日・別プロジェクト・別の版）で変わり得る |
| 集計 | Python 3.15.2 標準ライブラリのみ（`python3 -I`） 集計スクリプトは作業用でリポジトリに含めない |
| herdr の状態 | ペイン 5・エージェント 4・プラグイン 7（`[[events]]` を持つものなし） 統合は claude・codex とも未導入 調査中に 1 ペインのエージェントが Codex から Claude Code へ入れ替わった |
| Codex の標本 | `~/.codex/sessions` の 1 ファイル（232 行・756,605 バイト） 他の `rollout-*.jsonl` は開発機にない |
| Claude Code の標本 | `~/.claude/projects` の 12 ファイル（セッション 5・サブエージェント 7） 3 プロジェクト・3,772 レコード・約 14.6 MB |
| 件数の扱い | Claude Code のログは書き込み中のファイルを含む 件数は調査の途中で固定した 12 ファイルのスナップショット（ファイルサイズで固定） 再集計すると増える |

実行した確認と実行しなかった操作は §10

---

## 3. OD-02 herdr のイベントと照会

**イベントは購読で受けられる 実発火は 4 種を確認 統合未導入の機ではセッション ID が出ない（`agent list`・`get` は 0/4 `pane_updated` の `pane` は 0/169） 導入後の出方は未確認**

### 3.1 スキーマ

確認済み

- `herdr api schema --json`：`protocol` 22・`schema_version` 1（§3.1 の記載と一致）
- スキーマの種類：`request`・`success_response`・`error_response`・`event`・`subscription_event`
- `event` のイベント名 26 種：§3.1 の一覧と一致
- `request` のメソッド 102 種 イベントと照会に関わるもの
  - 購読：`events.subscribe`・`events.wait`
  - 照会：`agent.list`・`agent.get`・`agent.read`・`agent.explain`・`agent.wait`・`session.snapshot`・`pane.list`・`pane.get`・`pane.process_info`
  - エージェント側からの報告：`pane.report_agent`・`pane.report_agent_session`・`pane.release_agent`
  - プラグイン：`plugin.link`・`plugin.list`・`plugin.enable`・`plugin.action.*`・`plugin.log.list`
- 購読の種類（`events.subscribe` の `type`）27 種 ドット表記
  - 引数なし 24 種：`workspace.{created,updated,metadata_updated,renamed,moved,reordered,closed,focused}`・`worktree.{created,opened,removed}`・`tab.{created,closed,focused,renamed,moved}`・`pane.{created,closed,updated,focused,moved,exited,agent_detected}`・`layout.updated`
  - 引数あり 3 種：`pane.agent_status_changed`（`pane_id` 必須）・`pane.output_matched`（`pane_id`・`source`・`match` 必須）・`pane.scroll_changed`（`pane_id` 必須）
- 購読できないイベント：`pane_output_changed`（実機でも購読は `invalid_request`） `events.wait` の条件としては指定できる（`min_revision` つき）
- エージェントの状態の値：`idle`・`working`・`blocked`・`done`・`unknown`（エージェントからの報告で使える値は `done` を除く 4 種）

イベントの `data` の項目（スキーマ）

| イベント | `data` の項目 |
|---|---|
| `pane_created`・`pane_updated` | `type`・`pane`（PaneInfo） |
| `pane_exited`・`pane_closed`・`pane_focused` | `type`・`pane_id`・`workspace_id` だけ |
| `pane_agent_detected` | `type`・`pane_id`・`workspace_id` 必須 `agent`・`final_status`・`released` 任意 |
| `pane_agent_status_changed` | `type`・`pane_id`・`workspace_id`・`agent_status` 必須 `agent`・`display_agent`・`state_labels`・`title` 任意 |
| `pane_output_changed` | `type`・`pane_id`・`workspace_id`・`revision` |
| `workspace_*`・`tab_*`・`worktree_*`・`layout_updated` | WorkspaceInfo・TabInfo・WorktreeInfo・レイアウト（割愛） |

PaneInfo の項目

- 必須：`pane_id`・`terminal_id`・`workspace_id`・`tab_id`・`focused`・`agent_status`・`revision`
- 任意：`agent`・`agent_session`・`cwd`・`foreground_cwd`・`display_agent`・`label`・`title`・`terminal_title`・`terminal_title_stripped`・`state_labels`・`tokens`・`scroll`・`restore_error`

終了コードや終了理由を持つイベントはない（`pane_exited` は `pane_id`・`workspace_id` だけ）

### 3.2 `agent list`・`agent get`・`agent explain`

確認済み

- `herdr agent list`：`result.type` は `agent_list` 要素は `result.agents[]`
- `herdr agent get <pane>`：`result.type` は `agent_info` `result.agent` は list の要素と同じ項目
- 4 ペインすべてにある項目：`agent`・`agent_status`・`cwd`・`focused`・`foreground_cwd`・`pane_id`・`revision`・`state_change_seq`・`tab_id`・`terminal_id`・`terminal_title`・`terminal_title_stripped`・`tokens`・`workspace_id`
- 一部にある項目：`completion_seq`（2/4）
- スキーマにあり実測で 0/4 の項目：`agent_session`・`display_agent`・`interactive_ready`・`launch_pending`・`name`・`screen_detection_skipped`・`state_labels`・`title`
- cwd：`cwd` と `foreground_cwd` が 4/4
- ネイティブのセッション ID：`agent_session` が 4 ペインすべてで無い
- `tokens`：文字列の辞書 キーは `dir`・`elapsed`・`model`・`num` と 一部の `auto_directory_label`・`branch`・`summary`・`task` 表示用の値で作業内容が入り得るため収集しない
- `herdr agent explain <pane> --json`：画面の検出規則の評価結果
  - 項目：`agent`・`state`・`matched_rule`・`evaluated_rules[]`（`id`・`priority`・`region`・`state`・`matched`・`evidence`）・`manifest_source`・`manifest_version`・`remote_update_status`・`visible_blocker`・`visible_idle`・`visible_working` ほか
  - セッション ID と cwd は含まない
  - `evidence.region_preview` に画面の文字列が入るため記録しない
- `herdr api snapshot`：`workspaces`・`tabs`・`panes`・`layouts`・`agents` を 1 回で返す（`agents[]` は `agent list` と同じ項目）
- この機の状態判定は画面の検出規則による（`evaluated_rules`）

### 3.3 イベントの実発火

**受動観測 420 秒で 4 種が発火 状態の合図は `pane.agent_status_changed` が低頻度で扱いやすい**

方法（読み取りのみ）

- ローカルの Unix ソケット（`$HERDR_SOCKET_PATH`）へ接続し `agent.list` と `events.subscribe` だけを送る
- 購読：引数なし 24 種と `pane.agent_status_changed` を 4 ペイン分
- 記録：イベント名・`data` のキー名・列挙値だけ 値は破棄
- 実行：4 秒・30 秒・420 秒の 3 回と 応答の形の確認 1 回 以降は 420 秒の結果

結果

| 受信 | 件数 | 初回（秒） | 項目（観測した和集合） |
|---|---|---|---|
| `pane_updated` | 169 | 0.7 | `type`・`pane`（`agent`・`agent_status`・`cwd`・`focused`・`foreground_cwd`・`label`・`pane_id`・`revision`・`scroll`・`tab_id`・`terminal_id`・`terminal_title`・`terminal_title_stripped`・`tokens`・`workspace_id`） |
| `workspace_metadata_updated` | 34 | 30.2 | `type`・`workspace` |
| `pane.agent_status_changed`（subscription_event） | 10 | 96.0 | `agent`・`agent_status`・`pane_id`・`workspace_id` |
| `pane_agent_detected` | 2 | 314.2 | `type`・`agent`・`final_status`・`pane_id`・`released`・`workspace_id` |

観測から分かること

- 状態の値：`pane.agent_status_changed` は `working` 5・`idle` 2・`blocked` 2・`unknown` 1 `done` は観測なし
- `pane_agent_detected` の 2 件は 0.2 秒差 1 件は `released` が真で `final_status` が `idle` 同じペインでエージェントが入れ替わった（Codex から Claude Code）
- `pane_updated` は中央値 1.6 秒間隔 最大 14.3 秒 毎分 15〜40 件 合図に使うなら間引きが必要
- 接続直後の過去イベントの再送は見られなかった（最初のイベントは 0.7 秒後に 1 件）
- `pane.agent_status_changed` は購読時に `pane_id` が必須で 省略すると `invalid_request` 全ペイン一括の購読はできない ペインごとに購読し 新しいペインは `pane.created`・`pane.agent_detected` で追加する
- 受信の形：応答 `{"id":…,"result":{"type":"subscription_started"}}` の後は 1 行 1 イベント `{"event":…,"data":…}` subscription_event も同じ形で `event` がドット表記（1 リクエスト 1 接続 購読の接続は保持）
- 失敗の形：`{"id":…,"error":{"code":…,"message":…}}`（未知の購読の種類も `invalid_request`）

観測できなかったもの（ペインやタブの作成・終了を伴い 読み取りだけでは起こせない）

- `pane_exited`・`pane_closed`・`pane_created`・`pane_moved`・`pane_focused`
- `tab_*`・`workspace_created`・`workspace_closed`・`workspace_renamed`・`worktree_*`・`layout_updated`
- 状態 `done`

### 3.4 イベントを受ける方法

| 経路 | 仕組み | 常駐 | 状態 |
|---|---|---|---|
| ソケット購読 | Unix ソケットへ接続し `events.subscribe` を送る | 必要（接続を保持） | 確認済み（420 秒） |
| ソケットの 1 回待ち | `events.wait`（`match_event`・`timeout_ms`） | 不要 | スキーマのみ 未実行 |
| プラグインの event hook | `herdr-plugin.toml` の `[[events]]`（`on`・`command` の配列・`platforms`） 推定：イベントごとにコマンドを起動 | 不要 | スキーマとバイナリ内の文字列のみ 未実行 |
| CLI の待機 | `herdr agent wait`・`herdr pane wait-output` | 呼出中のみ | 対象ペインの指定が要り合図には不向き 未実行 |
| ポーリング | `herdr agent list`・`herdr api snapshot` | 不要 | 確認済み |

プラグインの event hook について

- `herdr` の CLI にイベント購読のコマンドはない（購読はソケットのみ）
- インストール済みのプラグイン 7 件は `[[events]]` を持たない
- `on` に指定できる名前の一覧はスキーマにない 未知のイベント名は登録時の警告になる（`plugin.list` の `warnings`）
- 推定：バイナリ内に 26 種のドット表記のイベント名の表（`pane.agent_status_changed`・`pane.output_changed` を含む）があり hook 名の検証表と読める
- 推定：実行時の環境変数にイベント名と JSON が渡る（バイナリ内の文字列 `HERDR_PLUGIN_EVENT`・`HERDR_PLUGIN_EVENT_JSON`）
- 登録は `herdr plugin link` で herdr の設定を変更するため未実施

### 3.5 pane とログの対応づけ

確認済み

- `agent_session`（`source`・`agent`・`kind`・`value`）はスキーマ上 `agent list`・`get` の要素（AgentInfo）と PaneInfo（`pane_created`・`pane_updated` の `pane`）にある 実測：`agent list`・`get` は 0/4 `pane_updated` の `pane` は 0/169
- 背景：herdr 統合が claude・codex とも未導入（`herdr integration status`）
- オーナーの Claude Code 設定にある herdr 向けフック 5 件は表示用メタデータの報告（`pane report-metadata`）だけでセッション ID を報告しない
- オーナーのメモ（`~/src/herdr-plugins/docs/herdr-api.md`）は セッション ID が `pane.get`・`agent.list` に出ず イベント（`events.subscribe`）の `AgentSessionInfo` にだけ現れると記す スキーマ 0.9.5 は `agent_session` を AgentInfo と PaneInfo に定義 どちらの出方も統合未導入の機では確認できていない
- 補助手段の実測
  - `cwd`・`foreground_cwd`：4/4 で取得
  - `terminal_title_stripped` が Claude Code ログの `aiTitle`・`customTitle`・`agentName` のいずれかと一致：Claude Code の 4 ペイン中 3 ペイン
  - `herdr pane process-info --pane <id>`：前面プロセスの `pid`・`argv`・`cmdline`・`cwd` を返す セッション ID は argv に出ない
  - `lsof`：Claude Code のプロセスは JSONL を開いたままにしない（0/4）ためファイルの特定に使えない
- ペイン ID は永続キーにならない：同じペイン ID のエージェントが Codex から Claude Code へ入れ替わった（`pane_agent_detected` 2 件で観測）

推定

- 統合を導入すると `agent_session.value` にセッション ID が入る（herdr 同梱の Codex 統合スクリプトが SessionStart で `agent_session_id` を報告する記述から）
- 導入は `~/.claude`・`~/.codex` のフック設定を変えるためオーナーの承認が必要 未実施

### 3.6 OD-02 の未確認

- `pane_exited`・`pane_closed`・`pane_created` ほかの実発火（§3.3）
- プラグインの event hook の実発火と `on` の許容名
- `events.wait` の挙動
- 統合導入後の `agent_session` の中身（`kind` が `id` か `path` か）
- 公式資料（plugins・socket-api・integrations）との照合：ネットワークを使わない方針のため未実施
- Pi 上の herdr の版：未確認（オーナーの環境操作が必要）

---

## 4. OD-03 ログの形式

**両ログとも JSONL で ID と cwd を持つ 種別は設計の記載より多く 変換表の修正が必要 観測した種別であり網羅ではない Codex は標本 1 ファイル**

### 4.1 Codex

標本：`~/.codex/sessions/YYYY/MM/DD/rollout-<日時>-<UUID>.jsonl` の 1 ファイル 232 行・最大行 38,080 バイト・解析失敗 0・末尾は改行・書き込み完了済み 観測期間は約 9 分間で `cli_version` は 0.169.0 の 1 版

レコード種別（`type` と `payload.type`）

| type | payload.type | 件数 | §3.2 |
|---|---|---|---|
| `session_meta` | なし | 1 | 記載なし |
| `turn_context` | なし | 3 | あり |
| `world_state` | なし | 3 | あり |
| `token_usage_record` | なし | 21 | あり |
| `event_msg` | `task_started` | 3 | あり |
| `event_msg` | `task_complete` | 2 | あり |
| `event_msg` | `turn_aborted` | 1 | 記載なし |
| `event_msg` | `thread_settings_applied` | 2 | あり |
| `event_msg` | `token_count` | 20 | あり |
| `event_msg` | `item_completed` | 78 | あり |
| `response_item` | `message` | 18 | あり |
| `response_item` | `reasoning` | 40 | あり |
| `response_item` | `function_call` | 4 | あり |
| `response_item` | `function_call_output` | 3 | あり |
| `response_item` | `custom_tool_call` | 15 | あり |
| `response_item` | `custom_tool_call_output` | 15 | あり |
| `response_item` | `additional_tools` | 2 | あり |
| `response_item` | `configuration_update` | 1 | 記載なし |

確認済み

- 最上位の項目：全レコードに `timestamp`・`ordinal`・`type`・`payload` `metadata` は `response_item` の 98 件だけ
- `ordinal`：0 から連続（0〜231）で行番号に当たる 設計のイベント ID に使う `ordinal`（1 行内の連番）とは別物
- `timestamp`：`YYYY-MM-DDTHH:MM:SS.mmmZ`（UTC） ファイル名の日時とディレクトリの日付は現地時間（開発機は +9 時間）
- セッション ID：`session_meta.payload.id` と `session_meta.payload.session_id`（同値）
- cwd：先頭の `session_meta.payload.cwd` ほか `turn_context.payload.cwd`・`thread_settings_applied` の `payload.thread_settings.cwd`・`world_state` の `payload.state.environments.environments.local.cwd` いずれも素の絶対パス ファイル内の異なる値は 1 種
- `event_msg/item_completed` の `payload.item.cwd`（コマンドごと 27/27）だけは `file://` URI の形 他の cwd と比べる前に `file://` を外す
- ほかの属性：`session_meta.payload.cli_version`・`session_meta.payload.originator`・`session_meta.payload.source`・`session_meta.payload.model_provider`・`session_meta.payload.git.branch`・`session_meta.payload.git.commit_hash`・`session_meta.payload.git.repository_url`・`turn_context.payload.model`・`turn_context.payload.effort`・`turn_context.payload.approval_policy`・`turn_context.payload.sandbox_policy.type`
- アカウント系の ID：`session_meta.payload.creator_account_id`・`session_meta.payload.creator_user_id` は保存しない
- 長大な指示文：`session_meta.payload.base_instructions.text`・`turn_context.payload.collaboration_mode.settings.developer_instructions`・`world_state.payload.state.agents_md.text`・`world_state.payload.state.host_skills.body` は保存しない（許可リスト方式で必要な項目だけ取り出す）
- ターン：`task_started` から `task_complete` まで 中断は `turn_aborted`（`payload.reason` は `interrupted`）で `task_complete` が無い `payload.turn_id` が `task_started`・`turn_context`・`task_complete`・`turn_aborted`・`token_usage_record`・`item_completed` にあり `payload.root_turn_id` が `task_started`・`turn_context`・`task_complete`・`token_usage_record` にある
- `response_item/message` の役割（`payload.role`）
  - `developer` 7 件：注入（権限・スキル一覧・ツール一覧など）
  - `assistant` 7 件：`payload.phase` は `commentary` 5・`final_answer` 2
  - `user` 4 件：人の発話は 2 件（`payload.internal_chat_message_metadata_passthrough.content_item_metadata[].provenance.type` が `user`） ほか 2 件は同じ項目が `agents_md`・`harness` の注入
  - `metadata.user_input_order` は `message` では人とエージェントの会話 9 件だけにあり 注入には無い
- ツール呼出：`custom_tool_call`（`payload.name` は `exec` のみ 15 件 `payload.input` は文字列）・`function_call`（`payload.arguments` は JSON 文字列） `payload.call_id` で `*_output` と対になる（19 呼出中 18 が対 1 件は出力なし）
- 使用量：`event_msg/token_count` 20 件と `token_usage_record` 21 件の 2 系統が併存する
- 思考：`response_item/reasoning` は `payload.encrypted_content` と `payload.summary` で平文の思考はない
- `event_msg/item_completed` の `payload.item.type`：`Reasoning` 40・`CommandExecution` 27・`AgentMessage` 8・`UserMessage` 2・`Extension` 1

終了コード（Codex）

- 供給源：`event_msg/item_completed` の `payload.item.type` が `CommandExecution` のものの `payload.item.exit_code`（整数）と `payload.item.status`（`completed`・`failed`）
- 実測：27 件 `payload.item.exit_code` は 0 が 24・1 が 1・127 が 1・128 が 1 `failed` は 0 以外の 3 件と一致
- 同じ item の項目：`payload.item.command[]`・`payload.item.cwd`・`payload.item.duration.secs`・`payload.item.duration.nanos`・`payload.item.aggregated_output`・`payload.item.parsed_cmd[]`・`payload.item.process_id`・`payload.item.source`
- `response_item/custom_tool_call_output` に数値の終了コードはない（`payload.output[]` は `type` と `text` の部品 2〜5 個）
- 対応づけ：`CommandExecution` の `payload.item.id` は `payload.call_id`（19 件）のどれとも一致しない（0/27 件 `Extension`・`AgentMessage` は各 1 件が一致） `custom_tool_call` と `custom_tool_call_output` の間に並ぶ `CommandExecution` を位置で対応づける
- 1 呼出あたりの件数：1 件が 10 呼出・3 件が 3 呼出・4 件が 2 呼出（`custom_tool_call` 15 呼出）
- 集約規則は未決（DD-06）：最後の 1 件・0 以外の最大・全件の一覧 のいずれにするか 15 呼出中 3 呼出に 0 以外を含み うち 2 呼出は 0 と 0 以外の混在 最後の 1 件が 0 以外なのは 1 呼出だけ 最後の 1 件だけを使うと 3 呼出中 2 呼出の失敗が見えない

### 4.2 Claude Code

標本：12 ファイル（調査の途中で固定） 3,772 レコード・約 14.6 MB・解析失敗 0・全ファイルの末尾は改行・最大行 375,291 バイト 観測期間は JST 2026-11-18〜19（暦日 2 日分）で 同一オーナーの 3 プロジェクト

置き場所

- セッション：`~/.claude/projects/<cwd を符号化した名前>/<sessionId>.jsonl`（5 ファイル）
- サブエージェント：`<プロジェクト>/<sessionId>/subagents/agent-<hex>.jsonl`（7 ファイル）と同名の `.meta.json`
- 大きな出力の本体：`<プロジェクト>/<sessionId>/tool-results/<id>.txt`
- JSONL でないもの：`memory/*.md`・`bridge-pointer.json`・`<sessionId>/custom-title.json`・`<sessionId>/ccr-tip.json`
- 符号化：先頭の cwd の英数字以外を `-` へ置換した名前が 3/3 で一致（`.`・`_`・空白を含むパスは未確認）

レコード種別（`type`）

| type | 件数 | §3.3 | 備考 |
|---|---|---|---|
| `assistant` | 913 | あり | 1 レコード 1 ブロック |
| `user` | 579 | あり | 人の発話・ツール結果・注入 |
| `api-request` | 436 | あり | API 要求の記録（`params`・`requestDigest` など） |
| `attachment` | 319 | あり | `attachment.type` 29 種（§6 に関連 2 種） |
| `api-request-blob` | 246 | あり | 会話内容の複製（`message`）を含む |
| `queue-operation` | 180 | 記載なし | `operation` は `enqueue`・`dequeue`・`remove`・`popAll` 待機中の発話の本文 `content` を持つ |
| `system` | 160 | あり | `subtype` 7 種 |
| `atis-latch` | 125 | あり | |
| `last-prompt` | 125 | あり | 直近の発話の複製 `lastPrompt` |
| `mode` | 100 | あり | |
| `permission-mode` | 99 | あり | |
| `file-history-snapshot` | 86 | 記載なし | |
| `bridge-session` | 80 | 記載なし | アカウント・組織の ID（`ownerAccountUuid`・`ownerOrganizationUuid`）を持つ |
| `agent-name` | 69 | 記載なし | |
| `custom-title` | 67 | 記載なし | |
| `relocated` | 61 | 記載なし | `relocatedCwd` |
| `ai-title` | 53 | 記載なし | |
| `tools-used` | 36 | 記載なし | |
| `api-request-shape` | 19 | 記載なし | |
| `file-history-delta` | 14 | 記載なし | |
| `cost-state` | 5 | 記載なし | |

確認済み

- セッション ID：`sessionId`（`session_id` が併記されるレコードは同値）
- `timestamp`：`assistant`・`user`・`system`・`attachment`・`queue-operation`・`api-request`・`api-request-shape`・`file-history-delta` の 8 種は常にあり 残る 13 種には無い（`events.occurred_at` は NULL 可で対応済み）
- cwd：レコードごとに `cwd` セッションの途中で変わる（セッション 5 ファイル中 4 ファイルで 2〜4 種 サブエージェントは各 1 種）
  - プロジェクトのディレクトリ名は起動時の cwd の符号化
  - ホームで起動したセッションは `cwd` を持つ 734 件中 462 件がホーム以外のディレクトリ（3 種 最多は 426 件）
- バージョン：同じファイルの中で 2.1.311 から 2.1.326 へ変わる（`version` はレコードごと）
- `entrypoint`：`cli`・`claude-desktop`・`sdk-cli`
- `assistant`
  - `message.content[]` は 1 レコードに 1 ブロック（`message.content[].type` が `text` 140・`thinking` 312・`tool_use` 461） 最上位の `apiBlockIndex` が 0 から付く
  - 同じ `message.id` が複数レコードにまたがる（913 レコードで 438 種 最大 8 レコード） `message.usage` は同じ `message.id` の全レコードで同一（複数レコードの 322 グループすべて）
  - `message.stop_reason`：`tool_use` と `end_turn`
- `user`
  - `message.content` は文字列（109）または部品の配列（470） 部品（`message.content[].type`）は `tool_result` 459・`text` 9・`image` 4
  - 人の発話：`isSidechain` が偽・`isMeta` が真でない・`origin.kind` が `human` に当たる 88 件のうち プレーンな本文 76・ラッパー（`<bash-input>` 7・`<command-message>` 3）・画像のみ 2
  - 除外する側：`isMeta` が真（注入 18 件）・サブエージェントの初回プロンプト（`isSidechain` が真）・`origin.kind` が `peer`・`<local-command-stdout>` などタグで始まる本文・中断の印（固定文言）
- `system`：`subtype` は `stop_hook_summary` 90・`turn_duration` 49（`durationMs`・`messageCount`）・`local_command` 11・`bridge_status` 4・`away_summary` 3・`informational` 2・`compact_boundary` 1 `level` は `suggestion`・`info`・`notice`・`warning` で `error` は 0 件
- `attachment.type` 29 種：`deferred_tools_record` 52・`environment` 32・`prompt_snapshot` 26・`remote_session_change` 22・`deferred_tools_delta` 21・`skill_listing` 20・`mcp_instructions_delta` 16・`agent_listing_delta` 14・`session_context` 14・`date` 14・`model` 13・`credential_org` 13・`auto_mode` 12・`queued_command` 11・`silent_turn_reminder` 10 ほか 14 種（各 1〜5 件）
- 大きな出力：`tool_result` の本文が `<persisted-output>` の形（2 件）で 先頭のプレビューと側ファイル `tool-results/<id>.txt` のパスを持つ `toolUseResult.persistedOutputPath`・`persistedOutputSize` も併記
- サブエージェント
  - `agent-<hex>.jsonl` の全レコードで `isSidechain` が真 `agentId` はファイル名の `<hex>` と一致
  - `sessionId` は親セッションの ID（親ディレクトリ名と一致）
  - `.meta.json` の項目：`agentType`・`isBuiltIn`・`description`・`toolUseId`（親の `Agent` 呼出の `tool_use.id`）・`spawnDepth`・`requestShape`・`requestNonInteractive`・`model`・`effort`・`finished`・`launchedWithDefaults`

終了コード（Claude Code）

- 数値の終了コード欄はない
- 失敗：`message.content[].type` が `tool_result` で `message.content[].is_error` が真 本文（`message.content[].content`）が `Exit code N` で始まる（Bash 23 件） このとき最上位の `toolUseResult` は文字列
- 成功：最上位の `toolUseResult` は辞書（Bash は `toolUseResult.stdout`・`toolUseResult.stderr`・`toolUseResult.interrupted`・`toolUseResult.isImage`・`toolUseResult.noOutputExpected` 260 件） `message.content[].is_error` は偽
- `message.content[].is_error` の分布（`tool_result` 459 件）：偽 260・真 30・欄なし 169
- `message.content[].is_error` が真の内訳：Bash の `Exit code N` 23・`Agent` 呼出のエラー 6・MCP ツールのエラー 1
- `toolUseResult.returnCodeInterpretation`（4 件 値は `No matches found`）：0 以外でも失敗ではない Bash があるため 失敗の判定は `message.content[].is_error` を使い 本文の文字列だけで判定しない
- 対応づけ：`message.content[].tool_use_id`（`tool_result`）と `message.content[].id`（`assistant` の `tool_use`）が一致（すべて同じファイル内で対応） ユーザーレコードの最上位 `sourceToolAssistantUUID` も併記

### 4.3 共通の注意

- 書きかけの行・切り詰め・世代交代は観測されなかった
- AT-05 のサンプル（書きかけ・切り詰め）は合成で作る
- 行の最大は Claude Code が 375,291 バイト Codex が 38,080 バイト 1 回の読み取り上限 8 MiB（設計値）に収まる
- ハーネスが注入したメッセージがログに混ざる（Codex：`response_item/message` の `payload.role` が `developer` のもの と `user` で `payload.internal_chat_message_metadata_passthrough.content_item_metadata[].provenance.type` が `harness`・`agents_md` のもの Claude Code：最上位 `isMeta` が真のもの） 学習の対象にしない
- 同じ内容が複数の種別に重複する（Codex の `item_completed` と `message` と `token_count`・`token_usage_record` Claude Code の `queue-operation`・`last-prompt`・`api-request-blob`） 取り込みで二重に数えない

### 4.4 OD-03 の未確認

- Codex の他の種別と版による変化（標本が 1 ファイル・1 版）
- Codex の再開（resume）・分岐・サブエージェント（`spawn_agent`）・圧縮時のログの形
- `session_meta.payload.history_mode`（値は `paginated`）の意味
- Claude Code の API エラー・失敗の記録形式（`system` の `level` が `error` のもの `isApiErrorMessage` を持つ `assistant` は 0 件）
- Claude Code のプロジェクト名の符号化（`.`・`_`・空白を含むパス）
- 書きかけの行・切り詰め・世代交代の実例
- Pi 上のログの置き場所・版・形式：未確認（オーナーの環境操作が必要）

---

## 5. DD-03 ファイル名の ID とネイティブ ID

**Codex のファイル名末尾の ID はネイティブ ID と一致（確認済み 1 ファイル） Claude Code も一致**

| 比較 | 結果 |
|---|---|
| Codex：ファイル名末尾の UUID と `session_meta.payload.id` | 一致（1/1） |
| Codex：同 `session_meta.payload.session_id` | 一致 |
| Codex：同 `payload.thread_id`（`token_usage_record` 21・`event_msg/item_completed` 78・`event_msg/thread_settings_applied` 2） | 全件一致 |
| Codex：同 `~/.codex/session_index.jsonl` の `id`（項目は `id`・`thread_name`・`updated_at`） | 一致（1/1） |
| Claude Code：ファイル名の UUID と `sessionId` | 一致（5/5） |
| Claude Code：サブエージェントの親ディレクトリ名と `sessionId` | 一致（7/7） |
| Claude Code：`agent-<hex>` と `agentId` | 一致（7/7） |

未確認

- Codex の再開・分岐で ID が変わるか（新しいファイルか同じ ID か）
- Codex のサブエージェントの ID
- `session_meta.payload.id` と `session_id` が異なるケース

仮置き「一致すると仮定」は「一致（確認済み 1 ファイル）」へ更新できる

---

## 6. DD-04 スキル利用の記録

**Claude Code は 3 経路で記録あり 起動の起点には 4 つ目の候補がある（推定） Codex は明示的な記録なし**

Claude Code（確認済み）

| 経路 | 場所 | 形 | 件数 |
|---|---|---|---|
| 帰属 | `assistant` の最上位 `attributionSkill` | 文字列（スキル名） 3 種 | 138 |
| 呼出 | `assistant` の `message.content[]`（`type` が `tool_use` で `name` が `Skill`） | `message.content[].input.skill`（文字列）・`message.content[].input.args`（任意） | 2 |
| 言及 | `attachment`（`attachment.type` が `skill_mention`） | `attachment.skillName` | 2 |
| 一覧（利用ではない） | `attachment`（`attachment.type` が `skill_listing`） | `attachment.names`・`attachment.skillCount`・`attachment.digests`・`attachment.isInitial`・`attachment.content` | 20 |

- 付与された 3 種のスキル名は `Skill` 呼出（2 種）と `skill_mention`（2 種）を合わせるとすべてに対応し `skill_listing` の `attachment.names` にも含まれる
- `attributionSkill` は最初の `Skill` 呼出より前にも付く：主セッションの 2 ファイルで 87 件中 40 件 サブエージェントは `Skill` 呼出を持たず 51 件すべて
- 付与は連続する `assistant` レコードに続き 一定の区間の後に外れる
- サブエージェント 7 ファイル中 4 ファイルは全 `assistant` レコードに付く 残り 3 ファイルは付かない 付く 4 ファイルのスキル名の起点はそのファイルの中に無い
- 関連：`assistant` の最上位 `attributionAgent`（文字列 348 件）・`attributionMcpServer` と `attributionMcpTool`（各 64 件）

起動の起点の候補（確認した並びと推定）

- 確認済み：主セッション 2 ファイルとも 最初の付与の直前に次の並びがある `message.content` が `<command-message>` で始まる `user`（`origin.kind` が `human`） → `isMeta` が真の `user` → `attachment`（`attachment.type` が `command_permissions`） → `assistant`（`attributionSkill` つき） 間に `last-prompt` などの付随レコードが入る場合がある
- 推定：slash コマンド（`<command-name>` にスキル名が入る）が起点になる 4 経路目 slash コマンド 6 件のうちスキル名のものは 3 件で 付与された 3 種のうち 2 種と同名 因果は未確認

Codex（確認済み 1 ファイル）

- 明示的な利用記録はない
- 一覧：`response_item/message` の `payload.role` が `developer` で 本文が `<skills_instructions>` で始まり `payload.internal_chat_message_metadata_passthrough.content_item_metadata[].provenance.type` が `skills`（2 件） 利用可能なスキルの一覧であって利用の記録ではない
- 間接的な痕跡：`event_msg/item_completed` の `payload.item.type` が `CommandExecution` で `payload.item.parsed_cmd[].type` が `read` かつ `payload.item.parsed_cmd[].name` が `SKILL.md`（2 件） エージェントが SKILL.md を読んだ記録
- 呼出を示す専用の項目（`<skill>` タグ・`skill_mention` 相当）は 0 件

仮置き「Claude Code だけ候補」は妥当 Codex は SKILL.md の読み取りコマンドからの推定になる（精度は未確認）

---

## 7. 匿名化サンプルの作り方

**許可リスト（閉じた一覧）にあるキーと値だけを残し 残りは既定で置換する 変換後に 構造と形式の一致・許可リスト外の文字列の残存 0・拒否リスト語の残存 0 を自動で検証し 人の目視で確認する**

### 7.1 原則

- 対象：`tests/memory/fixtures/` に置くすべてのサンプル（§13.1）
- 実ログの原本と中間ファイルを `tests/memory/fixtures/`・リポジトリ・チケットに置かない 変換は一時ディレクトリへ書く
- 既定は置換：許可リストにないキーと文字列値は置換する（残すものを列挙する方式 列挙漏れは置換される側に倒れる）
- 構造は写す：許可リストにあるキー名・型・入れ子・順序と 値の形式（§7.2）
- 本文は手書きの架空の短文にする
- 許可リストの限界：13 ファイル（2 日分）の観測から作る 未観測のキーや値は置換されるため サンプルに必要なキーが欠けないかは P1 で確認する

### 7.2 項目ごとの扱い

許可リストの内訳（本調査の 13 ファイルから作成 いずれも閉じた一覧）

- キー名 596：観測したキーのうち 識別子の形（英数字とアンダースコア）で 64 文字以下・ID 形でない・`mcp__` で始まらない・データ由来の辞書の子でないもの
- 組込みツールの入力のキー名 25（`command`・`file_path`・`old_string` ほか）
- 列挙値 233：`type`・`role`・`status` ほか 53 のキーごとに観測した値
- 組込みツール名 61・組込みエージェント種別 6

データ由来の辞書キー（許可リストに入れず `keyN` へ置換する）

- `trackedFileBackups`（キーはファイルパス）
- `wireToolInputs`・`wireIngestContext`（キーは `tool_use` の ID）
- `toolUseResult.answers`（キーは質問文）
- `properties`（ツールの入力スキーマの引数名）・`modelUsage`・`tools`（辞書のとき）・`top_level_tools`
- `tool_use` の `input`（許可リストにある組込みツールの引数名を除く）
- 文字列に埋め込まれた JSON のキー
- 許可リストにないキーは形によらず `keyN`（ID 形・パス形・拡張子つき・40 文字超を含む）

| 扱い | 項目 | 方法 |
|---|---|---|
| 残す | 許可リストにあるキー名 | そのまま |
| 残す | 許可リストにある列挙値：`type`（`payload.type`・`attachment.type`・`payload.item.type` ほか位置は問わない）・`subtype`・`level`・`role`・`phase`・`status`・`stop_reason`・`operation`・`mode` ほか 53 のキー名 | そのまま（キー名ごとの一覧にある値だけ） |
| 残す | 組込みツール名（`Bash`・`Read`・`Edit`・`Write`・`Agent`・`Skill`・`exec`・`wait` ほか 61 種）・組込みエージェント種別（6 種）・モデル名・版・`entrypoint` | そのまま |
| 残す | 数値・真偽値・null：終了コード・件数・トークン数・所要時間・`ordinal`・`apiBlockIndex` | そのまま |
| 置換 | `mcp__<server>__<tool>` 形のツール名（`name`・`tool_name`・`tools[]`） | `mcp__serverN__toolN` 同じ元は同じ名前 |
| 置換 | スキル名（`attributionSkill`・`skill`・`attachment.skillName`）・組込み以外のエージェント名（`attributionAgent` ほか） | `skill-N`・`agent-N` 同じ元は同じ名前 |
| 置換 | ブランチ名（`gitBranch` ほか） | `sample-branch`（`HEAD` は残す） |
| 置換 | 許可リストにないキー・データ由来の辞書キー | `keyN` 同じ元は同じ名前 |
| 置換 | 文字列に埋め込まれた JSON（`arguments`・`output`・`content`） | 解析して中身を同じ規則で変換し（キーはすべて `keyN`）再び文字列化 |
| 置換 | 自由文：発話・応答・ツール引数・ツール出力・タイトル・`lastPrompt`・`queue-operation` の `content`・`summary`・`task` ほか 許可リストにないすべての文字列値（ホスト名・リポジトリ・ファイル名・スラッグ・アカウントと組織の名前を含む） | 固定の架空文（短・中・長の 3 種） 出力系は行数を保つ |
| 一貫して置換 | UUID・接頭辞つき ID（`call_`・`toolu_`・`req_`・`msg_`・`resp_`・`item_`）・16 桁以上の 16 進文字列 | 同じ元は同じ偽の値へ 形式を保つ：UUID の形・接頭辞と桁数・16 進の桁数 `sessionId`＝ファイル名・`tool_use_id`＝`id`・`parentUuid`＝`uuid`・`call_id`・`agentId` の等値関係を保つ |
| 一貫して置換 | パス：`cwd`・`filePath`・`relocatedCwd`・ファイル名・プロジェクトのディレクトリ名 | `/Users/<名前>` を `/home/user` へ 各セグメントを `dirN` へ 同じセグメントは同じ名前 前方一致の関係を保つ 形式を保つ：`file://` URI（Codex の `event_msg/item_completed` の `payload.item.cwd`）は `file://` を残してパス部分だけ置換 |
| 一貫して置換 | 時刻：`timestamp`・`started_at`・`completed_at`・`started_at_ms`・`completed_at_ms`・`resets_at`・`create_time`・`backupTime`（所要時間の `duration_ms` などは数値として残す） | 先頭を 2026-01-01T00:00:00Z へ平行移動 間隔を保つ 形式を保つ：`YYYY-MM-DDTHH:MM:SS.mmmZ` の小数桁・日付だけの形は `2026-01-01` |
| 空にする | `thinking`・`signature`・`encrypted_content`・`rendered`・`text_elements` | 空文字 |
| 手書き | 各サンプルの本文 | §13.1 の想定シナリオに沿う架空の短文 実在の人物・組織・パス・コマンド出力を含めない |

### 7.3 手順

1. 元ログを読み取り専用で読み 一時ディレクトリへ変換結果だけを書く
2. 変換器でレコードごとに §7.2 の規則を適用する（許可リストにないものは置換）
3. 変換結果から最小の列（10〜40 行）を選び 必要なレコード種別だけを残す
4. 本文を手書きの架空文へ置き換える
5. §7.4 の検証を通す
6. 人の目視で 本文・パス・名前に実物の痕跡がないことを確認してから `tests/memory/fixtures/` へ置く
7. 新しい種別・キー・値を観測したら 許可リストへの追加を人が判断する（追加するまでは置換のまま）
8. 変換器と検証器は P1 のテスト資材として `scripts/` に置く案（本調査の試作は作業用でリポジトリに含めない）

discover のテストでは 一時ディレクトリへ実際の命名で複製して使う

- Codex：`YYYY/MM/DD/rollout-<日時>-<偽 UUID>.jsonl`
- Claude Code：`<符号化した偽 cwd>/<偽 sessionId>.jsonl` とサブエージェントの `<偽 sessionId>/subagents/agent-<偽 hex>.jsonl`

### 7.4 検証

自動で実行する検証

1. 構造と形式の一致：元と変換後を位置ごとに突き合わせる 配列の長さ・辞書のキー数・型が一致し キーは「同じで許可リストにある」か「`keyN`」のどちらか `file://`・ID の接頭辞と桁数・UUID の形・時刻の書式が位置ごとに同じ
2. 許可リスト外の文字列の残存 0：変換後の文字列とキーのうち 元のどこかにそのまま現れるもの（同じ位置でも別の位置でも）は 許可リスト（キー名・列挙値・組込みツール名・組込みエージェント種別 閉じた一覧）にあるものだけ（16 文字未満の識別子もこの完全一致で検出する） 元の文字列との 16 文字連続の共通部分も 許可リストの語で説明できるものだけ
3. 拒否リストの残存 0：元ログから抽出した語（ユーザー名・ホーム配下の各パスのセグメント・プロジェクト／リポジトリ／ブランチ／スキル／エージェント／MCP サーバ名・ファイル名・ホスト名・タイトル・スラッグ）が変換後に無い（許可リストと同じ語は除く 除いた語は人が目視で確認）
4. 秘匿情報の走査：ホームのパス・メール・URL・既知のトークン形式の残存 0 元の UUID と ID（接頭辞つき・16 進）の残存 0
5. 非 ASCII の残存 0（派生ファイルのみ 手書き部分は対象外）

試作の結果（13 ファイル Claude Code 12・Codex 1 合計 4,004 レコード）

| 標本 | レコード数 | キー（残す／置換） | 違反 | 16 文字連続（共通／許可リスト外） | 拒否リスト（語数／残存） | 元の UUID・ID の残存 | 走査・非 ASCII |
|---|---|---|---|---|---|---|---|
| Codex 1 ファイル | 232 | 5,208／74 | 0 | 362／0 | 121／0 | 0/77・0/127 | 0・0 |
| Claude Code セッション A | 62 | 2,953／283 | 0 | 265／0 | 96／0 | 0/54・0/51 | 0・0 |
| Claude Code サブエージェント B | 39 | 2,081／208 | 0 | 209／0 | 78／0 | 0/37・0/76 | 0・0 |
| Claude Code サブエージェント C | 60 | 3,039／221 | 0 | 217／0 | 86／0 | 0/58・0/84 | 0・0 |
| Claude Code セッション D | 343 | 10,430／567 | 0 | 387／0 | 115／0 | 0/236・0/238 | 0・0 |
| 13 ファイル合計 | 4,004 | 147,732／7,448 | 0 | 3,634／0 | 885／0（13 ファイルの和集合で全出力を検査） | 0/3,165・0/3,422 | 0・0 |

- 比較した位置は合計 187,244 そのままの文字列 42,314 件はすべて許可リストにある 形式を確認した文字列 23,670 件で変化 0
- 標本 D：`trackedFileBackups` のキー 6 個（元は実在のファイルパス）は すべて `keyN` 13 ファイル全体では 105 個（4 ファイル）がすべて `keyN`
- 対照実験：旧規則（キーを残す規則）の出力を同じ検証器にかけると 標本 D で 違反 318 件（許可リスト外のキー 218・キーの置換形式 34・同じ位置の許可リスト外の完全一致 3・形式 1・位置を問わない一致 62）・拒否リスト語 9（ファイル名とディレクトリ名）・許可リスト外の 16 文字連続 29 を検出した
- 注入試験：実名・スキル名・プロジェクト名を含む文字列・データ由来のキー・長い断片を故意に混入した 5 通りと 形式の変更（`file://` の削除・ID 接頭辞・時刻の小数桁・UUID の形）4 通りをすべて検出した
- 変換後の大きさは元の約 3〜7 分の 1（756,605 → 169,373 バイトなど 13 ファイルで 2.7〜7.1 倍）
- 試作で見つかった不具合（規則に反映済み）
  - 種別の値 `item_completed` を接頭辞つき ID と誤判定した → ID の判定は数字を含む場合に限る
  - `type` が辞書の場合（ツールの入力スキーマの `properties.type`）に落ちた → 文字列のときだけ種別として扱う
  - 旧規則はデータ由来の辞書キーを残した（`trackedFileBackups` のパス 105 個ほか）→ 許可リスト方式へ変更（レビュー指摘 R-01）

保証する範囲

- 許可リストにない文字列とキーが残らないこと 拒否リストの語と元の UUID・ID が残らないこと 形式が保たれること
- 保証しないもの：許可リストの語に固有名が混ざる場合（許可リストは人が確認する） 拒否リストに載らない種類の固有名 数値から推測できる作業量や時間帯 そのため人の目視を併用する

### 7.5 サンプルごとの組み立て（§13.1）

| サンプル | 組み立て（実ログの構造を写した最小列） |
|---|---|
| `codex_basic.jsonl` | `session_meta` → `event_msg/task_started` → `response_item/message`（`payload.role` が `user` で `payload.internal_chat_message_metadata_passthrough.content_item_metadata[].provenance.type` が `user`） → `response_item/custom_tool_call` → `event_msg/item_completed`（`payload.item.type` が `CommandExecution` で `payload.item.exit_code` が 0 `payload.item.cwd` は `file://` URI） → `response_item/custom_tool_call_output` → `response_item/message`（`payload.role` が `assistant` で `payload.phase` が `final_answer`） → `event_msg/task_complete` |
| `codex_fix_after_error.jsonl` | 上の列で 1 回目の `payload.item.exit_code` を 1（`payload.item.status` は `failed`）にし 人の訂正の `response_item/message` の後に 2 回目を 0 にする |
| `claude_basic.jsonl` | `user`（`origin.kind` が `human`） → `assistant`（`message.content[].type` が `tool_use` で `name` が `Bash`） → `user`（`message.content[].type` が `tool_result` で `message.content[].is_error` が偽） → `assistant`（`message.content[].type` が `text`） → `system`（`subtype` が `turn_duration`） |
| `claude_correction_once.jsonl` | `message.content[].is_error` が真の `tool_result`（本文先頭 `Exit code 1`） → 人の訂正の `user` → 成功の `tool_result` |
| `partial_line.jsonl` | 上のいずれかの最終行を途中で切る（末尾の改行なし） 実ログで未観測のため合成 |
| `rotated/` | 同じパスの 2 世代 世代 1 を切り詰め 世代 2 を別内容で再作成（`dev_ino` と先頭 4,096 バイトが変わる） 合成 |
| `unknown_format.jsonl` | 未知の `type`（架空の種別名）の行・壊れた JSON の行・既知の種別で必須の項目を欠く行を各 1 件 |
| `secrets.jsonl` | 本文にダミーの鍵・トークン・メールを埋める 形式だけ模倣し 実在の値は使わない |
| `long_build_success.jsonl` | Codex：`aggregated_output` に同じ定型行を反復 Claude Code：`<persisted-output>` の形の本文（先頭プレビューと側ファイルのパス） |
| `mixed_errors.jsonl` | 同一文面の `Exit code 1` を複数と 1 件だけ異なる例外（スタックトレースの形の架空文） |
| `chitchat.jsonl` | ツール呼出なし 人の発話と `assistant` の `text` だけ |
| `interrupted.jsonl`（追加提案） | Codex：`event_msg/turn_aborted`（`payload.reason` が `interrupted`）で `task_complete` なし Claude Code：中断の印（固定文言）を持つ `user` と `tool_result` |

`interrupted.jsonl` は基本設計 §10.1 の「中断」に当たり 詳細設計 §13.1 に無い

---

## 8. 詳細設計への反映事項

**§7.2 は両アダプタとも修正が必要 §3 と §15 は確認済みの内容へ更新できる**

### 8.1 §3.1・§11 herdr

- 購読名はドット表記（`pane.exited`）で 受信の `event` は `pane_updated` 形式 `pane.agent_status_changed` だけは `pane_id` 必須の subscription_event（全ペイン一括は不可） `hints.name` の表記を決める
- 合図は `pane.agent_status_changed`（ペイン別）と `pane.agent_detected` を軸にする `pane_updated` は頻度が高く（毎分 15〜40 件）間引きが要る
- `pane_exited`・`pane_closed` は `pane_id`・`workspace_id` だけで終了理由を持たない 実発火は未確認
- 要検証「`agent list`/`get` の項目」は確認済みにできる：cwd あり セッション ID は統合未導入の機では出ない（0/4 導入後と events での出方は未確認）
- 要検証「プラグインからイベントを受ける方法」は §3.4 の 5 経路で更新できる 実発火は未確認
- P1 の発見と取込は herdr のイベントなしで成立する（設計どおり 補助情報は `agent list` の読み取りで足りる）

### 8.2 §3.2・§3.3 ログ

- Codex に `session_meta`（先頭 1 件）・`response_item/configuration_update`・`event_msg/turn_aborted` を追加する
- Claude Code の種別を 10 種から 21 種へ広げる（§4.2 の表）
- Claude Code のサブエージェントの置き場所：`<プロジェクト>/<sessionId>/subagents/agent-<hex>.jsonl`（要検証欄を確認済みへ）
- 「ファイル名の ID とネイティブ ID の対応」は確認済み（1 ファイル）

### 8.3 §7.1 発見と照合

- Codex のネイティブ ID を `session_meta.payload.id` で確定する（ファイル名末尾と同値） cwd は `session_meta.payload.cwd`
- Codex のファイル名の日時とディレクトリの日付は現地時間 レコードの `timestamp` は UTC
- Claude Code の `glob` は 2 パターンにする：`projects/*/*.jsonl` と `projects/*/*/subagents/agent-*.jsonl` `.json`・`.md`・`.txt` は除外
- Claude Code の cwd はセッションの途中で変わる セッション単位の `cwd` と `project_id` では取りこぼす → イベント単位の cwd で project を判定するか 最頻の cwd を使うかを決める（新しい未決事項）

### 8.4 §7.2 変換表 Codex

- `response_item/message`（`payload.role` が `user`）：`payload.internal_chat_message_metadata_passthrough.content_item_metadata[].provenance.type` が `user` のものだけ `user_message` にする 他は注入で `session_meta` または保存しない `payload.role` が `developer` は保存しない
- `event_msg/item_completed`：現行は「保存しない」 `payload.item.type` が `CommandExecution` のものは終了コードの供給源 `tool_result` に `payload.item.exit_code`・`payload.item.status`・`payload.item.duration` を載せる `custom_tool_call` とは位置で対応づける（呼出と出力の間に 1・3・4 件） 1 呼出に複数件ある場合の集約規則（最後の 1 件・0 以外の最大・全件の一覧）は DD-06 で決める `payload.item.cwd` は `file://` URI の形 `Reasoning`・`AgentMessage`・`UserMessage`・`Extension` は重複で件数だけ
- `event_msg/turn_aborted`：`turn_end`（中断）にする（現行では `unknown`）
- `session_meta`：`session_meta` にする 許可リスト方式で `session_meta.payload.cwd`・`session_meta.payload.cli_version`・`session_meta.payload.model_provider`・`session_meta.payload.git.branch` ほかだけ取り出し 指示文とアカウント系 ID は捨てる
- `turn_context`・`world_state`：長大な指示文を含むため 許可リスト方式で `turn_context.payload.cwd`・`turn_context.payload.model`・`turn_context.payload.effort`・`turn_context.payload.approval_policy`・`turn_context.payload.sandbox_policy.type` だけ取り出す
- `token_count` と `token_usage_record` は同じ使用量の 2 系統 `usage` はどちらか 1 つ（`token_usage_record` は `payload.session_id`・`payload.turn_id`・`payload.response_id` を持つ）
- `response_item/configuration_update`：保存しない（件数だけ）

### 8.5 §7.2 変換表 Claude Code

- `user`：人の発話は `isSidechain` が偽・`isMeta` が真でない・`origin.kind` が `human` かつ タグで始まるラッパーでないもの `isMeta`・`<local-command-*>`・`<command-name>`・`<bash-input>`・サブエージェントの初回プロンプトは `user_message` にしない
- `assistant`：1 レコード 1 ブロック `message.content[].type` が `text` → `assistant_message` `tool_use` → `tool_call` `thinking` → 保存しない `message.usage` は `message.id` ごとに 1 回だけ数える
- `tool_result` の終了コード：`message.content[].is_error` が真で `message.content[].content` が `Exit code N` で始まるものから取る 数値の欄はなく 最上位 `toolUseResult` の型は辞書・文字列・配列に分かれる
- `system`：`turn_duration` → `turn_end`（所要時間つき） `compact_boundary` → 圧縮の境界として件数 ほかの `subtype` は保存しない `error` を判定できる `level`・`subtype` は未観測
- 新しい 11 種別：保存しない（件数だけ） `ai-title`・`custom-title`・`agent-name`・`relocated` は `session_meta` の候補 `bridge-session` のアカウント系 ID は捨てる
- `api-request-blob`・`queue-operation`・`last-prompt` は会話内容の複製を含む 保存しない
- スキル利用の記録（`assistant` の `attributionSkill`・`Skill` の `tool_use`・`attachment` の `skill_mention`・slash コマンドの `user`）を DD-04 で使うなら `safe_payload` に載せる項目を決める（現行の表は `attachment` を保存しない）
- 大きな出力：本文は `<persisted-output>` のプレビュー 全文は `tool-results/<id>.txt` 読むかどうかを決める（読まない場合はプレビューだけでマスク・Triage する）

### 8.6 §13.1 サンプル

- 「中断」のサンプルを追加する（基本設計 §10.1 は中断を要求）
- 長大出力の形が Codex（`aggregated_output`）と Claude Code（`<persisted-output>`）で異なる `long_build_success.jsonl` を両方の形で用意する
- 作り方は §7 のとおり（許可リスト方式 既定は置換 変換器と検証器は P1 で作る）

### 8.7 §15 未決事項

| ID | 更新案 |
|---|---|
| OD-02 | 購読・項目・実発火の一部を確認済み 残り：`pane_exited` ほかの実発火・プラグイン hook・Pi の版 |
| OD-03 | Claude Code は 21 種で更新（観測した種別であり網羅ではない） Codex は標本 1 ファイルのため追加標本が必要（別日・別プロジェクト・再開・サブエージェント・中断・失敗コマンドを含む） |
| DD-03 | 確認済み（Codex 1 ファイル・Claude Code 5/5） 再開・分岐は未確認 |
| DD-04 | Claude Code は 3 経路で確認済み（slash コマンド起点の 4 経路目は推定） Codex は明示記録なし |
| DD-05（提案） | Claude Code のセッションの cwd が途中で変わる場合の project 判定 |
| DD-06（提案） | 終了コードの抽出規則（Codex：`item_completed` の位置対応と 1 呼出に複数件ある場合の集約（最後の 1 件・0 以外の最大・全件の一覧）Claude Code：`message.content[].is_error` と `Exit code N`） |
| DD-07（提案） | 使用量の重複排除（Codex：2 系統 Claude Code：`message.id`） |
| DD-08（提案） | 大きな出力の側ファイル（`tool-results/*.txt`）を読むか |
| OD-09（提案） | herdr 統合（`integration install`）の導入可否 導入するとセッション ID の補助が得られるが `~/.claude`・`~/.codex` のフック設定が変わる（OD-08 は基本設計 §11.3 で使用済み） |

---

## 9. 未確認と必要な操作

**Pi はすべて未確認（オーナーの環境操作が必要） 開発機では発火の操作と追加標本が足りない**

Pi（未確認 オーナーの環境操作が必要）

| 項目 | 必要な操作（読み取りのみ） | 確認すること |
|---|---|---|
| herdr の版とスキーマ | `herdr --version`・`herdr api schema --json` | protocol 22・schema_version 1 と同じか |
| herdr の統合 | `herdr integration status` | claude・codex が導入済みか 導入済みなら `agent_session` が付く可能性 |
| `agent list` の項目 | `herdr agent list` | `cwd`・`agent_session` の有無 |
| ログの置き場所と版 | `ls ~/.codex/sessions ~/.claude/projects`・`codex --version`・`claude --version` | パス構造と版が開発機と同じか |
| ログ形式 | Pi のログ数ファイルで §4 と同じ集計 | 種別・ID・cwd・終了コードの持ち方 |
| Python と SQLite | 下のコマンド | 3.11 以上・FTS5 が有効か |
| 実行場所（OD-01） | 上の結果を見てオーナーが判断 | Pi か Mac mini か |

Pi で Python・SQLite・FTS5 を確かめるコマンド（案）

```bash
python3 --version
python3 -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('create virtual table t using fts5(x)'); print(sqlite3.sqlite_version, 'fts5 ok')"
```

開発機で追加が必要なもの

- Codex の追加標本：別日・別プロジェクトで数セッション（再開・サブエージェント・中断・失敗コマンドを含む） 通常の作業で貯める
- `pane_exited`・`pane_closed`・プラグイン hook の実発火：隔離した名前付きセッション（`herdr --session <名前>`）でペインを作成・終了して購読する（新しいサーバプロセスとペインの作成・終了を伴うためオーナーの承認が必要）
- herdr 統合の導入：オーナーの判断（OD-09 提案）
- 公式資料との照合：ネットワーク参照が必要

---

## 10. 実行した確認

読み取りのみ 操作系・ssh・Pi への接続・ネットワーク送信・ログの書き換えは行っていない

実行した確認

| 対象 | コマンドと手段 | 結果 |
|---|---|---|
| herdr の版 | `herdr --version`・`herdr status` | 0.9.5・stable・protocol 22・サーバ稼働中 |
| CLI の構成 | `herdr --help`・`herdr api --help`・`herdr agent --help`・`herdr plugin --help`・`herdr integration --help`・`herdr pane --help` ほか各 `--help` | 購読の CLI なし（待機は `agent wait`・`pane wait-output`） |
| スキーマ | `herdr api schema --json` | 5 種のスキーマ イベント 26・購読 27・リクエスト 102 |
| 状態の照会 | `herdr api snapshot`・`herdr agent list`・`herdr agent get w1:p1`・`herdr agent get w3:p1`・`herdr pane get w1:p1` | §3.2 |
| 検出の説明 | `herdr agent explain w1:p1 --json` | 規則の評価結果 画面の文字列は記録せず |
| プラグイン | `herdr plugin list`（`--json` あり） | 7 件 `[[events]]` なし |
| 統合 | `herdr integration status` | claude・codex は未導入 |
| プロセス | `herdr pane process-info --pane <id>`・`lsof -n -P -p <pid>` | §3.5 |
| 手引き | `herdr --skill`（ローカルの出力を読む） | CLI と ID の仕様 |
| オーナーの設定とメモ（読み取り） | `~/.claude/settings.json` のフック定義・`~/src/dotfiles/herdr/bin/herdr-agent-meta` が呼ぶ herdr の API 名・`~/src/herdr-plugins/docs/herdr-api.md` | §3.5 |
| Codex の付随ファイル | `~/.codex/session_index.jsonl`・`~/.codex/history.jsonl` のキー名と件数だけ（`history.jsonl` の本文は読まない） | §5 |
| 実発火 | Python 標準ライブラリでローカルのソケットに `agent.list` と `events.subscribe` | 4 秒・30 秒・420 秒 §3.3 |
| 購読の拒否 | `events.subscribe` に `pane.output_changed`・未知の種類・`pane_id` なしの `pane.agent_status_changed` を各 1 回 | いずれも `invalid_request`（購読は成立せず状態は変わらない） |
| バイナリ | `strings` で herdr のバイナリを走査 | hook の環境変数名・イベント名の表・統合スクリプトの報告項目（推定の根拠） |
| ログ（Codex） | `find`・`stat`・Python 標準ライブラリで構造を集計（1 ファイル） | §4.1 |
| ログ（Claude Code） | 同上（12 ファイル）と付随する `.json` のキー名 | §4.2 |
| 版 | `codex --version`・`claude --version` | 0.169.0・2.1.311 |
| レビュー指摘の再確認 | 同じログを読み取りのみで再集計（`attachment.type` の全種・`file://` の cwd・1 呼出あたりの `CommandExecution` の件数と ID の一致・`attributionSkill` の位置と直前の並び・観測期間） | §2・§4・§6 |
| 匿名化の試作 | 一時ディレクトリで許可リスト方式の変換と検証（13 ファイル）旧規則の出力での対照実験・故意の混入による注入試験 | §7.4 |

実行しなかった操作

- herdr：`send-keys`・`prompt`・`start`・`focus`・`rename`・`wait`・`attach`・`plugin link`・`plugin enable`・`plugin install`・`integration install`・`server stop`・`update`・`--machine`・`--remote`
- ssh・Pi への接続・ネットワークへのアクセス・ログの書き換え
- ログと画面の本文のファイルへの転記（記録はキー名・件数・型・列挙値だけ）
