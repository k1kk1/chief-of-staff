# COS Memory コマンドの詳細

COS Memory の詳しい使い方。公開コマンドは `cos <command>` に統一しています。開発中のリポジトリでは `PYTHONPATH=src python3 -m cos_memory <command>` でも実行できます。旧 `cos-memory` 実行スクリプトは廃止され、実行時互換性はありません。既存の登録済み hook・launchd は自動変更されません。切替はオーナー承認後、指定手順で行ってください。概要はリポジトリ直下の [README](../../README.md) を参照してください。

## セッションログを chat に同期する

`cos chat sync` は、設定済みの Codex・Claude Code のログ、`~/.pi/agent/sessions/` の Pi JSONL、設定した Hermes DB（既定の source は `local`）を発見し、秘匿化して session 別の chat log に冪等に取り込みます。初回は `cos init` 後、必要に応じて `~/.cos-memory/config.toml` の `sources` と `[conversation]` を設定して実行します。

```sh
cos chat sync
```

- `cos chat sync --help` に追加オプションはありません。同期は概ね2秒の処理予算で区切り、未処理分は次回に回します（入力ファイル全体の読込・解析時間を含む厳密な wall-clock 上限ではありません）。同一メッセージの再取込は重複しません。
- `Task Workspace` の起動記録と返却記録は、session ID・作業ディレクトリ・返却本文が一意に対応するときだけ delegate / return の参照を結びます。曖昧・不足時は未結合で保持します。
- これはログ取込・本文保存・参照付けの機能です。各形式は合成データで確認しており、実ログでは未検証です。

## セッション会話の view を表示する

`cos chat view <log>` は、同期済みの session log を指定予算内で全体を覆う view として表示します。既定予算は 65,536 UTF-8 bytes で、`--budget` で変更できます。

```sh
cos chat view 'session:claude_code:<session-id>'
cos chat view 'session:pi:<session-id>' --budget 32768
```

予算を超えて枝を畳む場合は、`[functions].ct_summary` で選ばれた既存の実行役（サブスクリプション内のみ）を使い、日次 200,000 トークンを `chat_summary_usage` に記録します。この枠は `learn` の日次枠とは別です。呼出し前に入力byte数と512byte出力目標の保守的な予約をDBへ確定し、残量が足りなければ実行せず「未要約」の暫定行にします。失敗時やusage不明時は予約を消費として保持し、クラッシュしても予約が残るため同日の呼出しを繰り返しません。実usageが予約を超えた場合は超過分も記録し、その日の後続要約を止めますが、Providerが応答後にusageを返すため単一呼出しが残量を超える可能性はあります。`ct_summary` の実行役が無い場合も暫定行を返します。実ログ・実モデル・ネットワークは使わず、合成データ・一時 DB・Mockで確認しています。

## MCP から session log をたどる

`cos chat mcp --log <自分のlog ID>` は、指定した session を自分の log として標準入出力の MCP server を起動します。設定のアクセス範囲が project の場合は同じ project の log だけを返し、全体アクセスの場合だけ project 未確定を含む全 log を扱います。

```sh
cos chat mcp --log 'session:pi:<session-id>'
```

公開する道具は `memory_view`・`memory_zoom`・`memory_date`・`memory_logs`・`memory_search`・`memory_origin` です。`view` は既存の chat tree view API を使い、MCP 内では要約 Provider を呼びません。`zoom` は文字列本文を25,000文字単位で `page` 指定でき、範囲外の参照先 ID は隠します。現在の旧 knowledge origin 形式は session scope を証明できないため `memory_origin` で未対応として返します。AIDD-116 の由来表が統合された後に接続します。

## Pi の会話を登録して同期する

Pi session は自動探索されません。取り込む JSONL session と会話先を明示して登録します。

```sh
cos ct pi register --session /path/to/session.jsonl --conversation main
cos ct pi register --session /path/to/branch.jsonl --conversation cos-orchestrator:global --leaf ENTRY_ID
cos ct sync
```

- `--conversation` は必須です。同じ session path は1つの会話にだけ登録でき、登録済み path の会話先や branch は変更できません。
- branch が1つなら `--leaf` は省略できます。複数の leaf がある session は `--leaf ENTRY_ID` で現在の leaf を指定してください。登録時に session header・session ID・会話ID・leaf を検証し、不正な入力は登録しません。
- 既定の `ct sync` は登録済み Pi session を増分取込し、その後に通常の同期処理を行います。追記は既存 branch 上に限り、登録した会話に追加されます。登録していない Pi session は同期対象になりません。
- `ct ingest --pi-session PATH --conversation ID [--pi-leaf ENTRY_ID]` による従来の明示取込も引き続き使えます。Pi の session format は合成 JSONL で確認していますが、実ログでは未確認です。

## learn（会話から知識を作る）

`learn` は取込・triage のあと、実行役（既定は Pi の `openai/gpt-6-luna`）に 1 件ずつ判定させ、検証を通った project の知識（memory）だけを公開します。`--limit` の既定は 5 件で、公開・学習なし・失敗の件数を表示します。`daily_token_budget`（`general.timezone` の 0:00 からの合計）に達すると停止します（終了コード 4）。失敗は種別（`<実行役>UsageLimit`・`Timeout`・`Unavailable`・`Exit`・`NoResponse`（例 `PiUsageLimit`・`ClaudeExit`）と `validation`）ごとの件数を表示します（応答本文・実行役のエラー文は出しません）。どの実行役でも利用上限では、その job を試行回数を増やさず queued に戻して次の job を呼ばずに停止し（終了コード 4）、上限の解除後に `learn` を再実行すると続きから再開します。

同じ project で 発話・最終報告・操作が処理済みの要約と同じ job は モデルを呼ばず `duplicate` に数えます（`--limit` に数えません）。公開中と同じ文（NFKC・空白・末尾の句点をそろえて比較）の候補も保存せず `duplicate` に数えます。公開中の知識は新しい順に最大 20 件が入力に入り、進行中の作業や日付に依存する現状は知識にしない規則です。

`~/.cos-memory/config.toml` の設定です。`init` の雛形は `provider = "pi"`・モデル `openai/gpt-6-luna` ですが、`init` だけでは何も送らず、`projects` が空の間は `learn` は実行されません。設定キー自体が無いときの既定は `none`（実行役を起動しない）です。

実行役の選び方（どれもインストールは任意で、使うものだけ必要です）:

| 実行役 | 既定モデル | 既定 effort | 送信先 |
| --- | --- | --- | --- |
| `pi` | `openai/gpt-6-luna` | `medium` | Pi が設定している外部サービス |
| `codex` | `gpt-6-luna` | `low` | Codex CLI のサービス |
| `claude` | `claude-sonnet-5-5` | 指定なし（記録も空） | Claude Code のサービス |
| `apple-fm` | `fm/system`（Pi 経由） | `off` | 端末上のモデル（応答が短い制約があり長い応答は検証で落ちることがあります） |

Hermes はツールを止める方法を確認できないため実行役として未対応です（由来の記録はできます）。実行役ごとに送信先の外部サービスが異なります（`apple-fm` を除く）。API キーの環境変数は子プロセスへ渡しません。`learn --provider <実行役> --model <モデル> --effort <段階>` はその 1 回だけ設定より優先されます。`--provider` だけを指定したとき、設定と同じ実行役なら設定のモデルと effort を、違う実行役ならその実行役の既定を使います。許可する effort は実行役ごとに検証し、不正は設定エラーです。使った実行役・モデル・effort は公開した知識の版ごとに保存し、`knowledge list` に `by=<実行役>/<モデル>/<effort>` と表示します（未記録は `-`）。`knowledge add` の `--provider --model --effort` は自由入力（64 文字まで）で、任意の実行役名を由来として記録できます。

```toml
[review]
provider = "pi"

[review.models]
review = "openai/gpt-6-luna"   # 空なら実行役の既定

# [review] に effort = "low" を足すと effort を固定できる
```

```sh
cos learn --limit 5
cos knowledge list   # 公開中の知識と由来の digest
```

応答時間・トークン・件数は `audit_metrics`（`learn` と `learn_run`）に記録します。Pi 1.6.0 の自動再試行は設定ファイルでしか止められず、`learn` はユーザー設定を書き換えないため止めていません（既知の問題）。

## はじめての利用

以下のコマンドは `cos` に続けて実行します（例 `cos init`）。

1. `init`：`~/.cos-memory/` に DB・`config.toml`・`redact.key` を作る。
2. `config.toml` を編集する：`[[projects]]` の `id` と `paths` を実際の project に合わせ、`[review]` に `provider = "pi"` を書く（上の設定例）。
3. `learn`：取込・triage のあと選んだ実行役で知識を作る。
4. `knowledge list`：公開された知識と id を確認する。
5. `launch`（`cos launch`）：その project の知識を渡して Codex を起動する。
6. 誤りがあれば `knowledge revoke <id> --reason <理由>` で取り消す。

```sh
cos launch                         # cwd が config の paths 内にある project の知識を渡す
cos launch --project my-project -- --model gpt-x   # -- の後ろは codex へそのまま渡す
cos launch --print                 # 渡す内容を表示するだけ（起動しない）
cos knowledge add "文" [--project ID] [--by 作成者] [--note 根拠]   # 手動で知識を公開（300文字まで 秘匿化の対象は拒否）
cos knowledge list [--origin manual|auto]   # 手動 / 自動を表示し 絞り込める
# 自動の知識にモデルが添えた不確かな点は「  未確認: ...」として最大3点・各150文字で list と cos launch に出る
cos knowledge revoke <id> --reason "もう当てはまらない"   # 手動の知識にも効く
cos backup [--output PATH]              # DB のコピー（既定は ~/.cos-memory/backups/ 権限 0600 上書きしない）
```

- `cos launch` は `codex -c developer_instructions=...` で渡す。利用者の設定・`AGENTS.md`・`CLAUDE.md`・`~/.codex` は書き換えない。知識が 0 件なら何も渡さずに起動する。
- 渡す内容は「利用者の現在の指示とリポジトリの規則が優先する」旨と、各知識の id を含む。
- 取り消した知識は次の `cos launch` に含まれず、文と理由が同じ project の次の `learn` の入力に「再提案しない知識」として入る（新しい順に最大 5 件）。

### Claude Code に自動で渡す（SessionStart フック）

```sh
cos hook install claude [--project-dir PATH]     # <project>/.claude/settings.local.json へ追加（既定は cwd 許可 project の中だけ）
cos hook uninstall claude [--project-dir PATH]   # 自分のフックだけを外す
```

- 入れたあとは Claude Code を普段どおり起動するだけで、`startup` / `clear` / `compact` のたびにその project の公開中の知識（新しい順・最大9,000文字）が文脈に加わる。`resume` は保存済みの文脈が再生されるので対象外。
- 入ったかどうかは Claude Code の `/hooks` で確認できる。設定ファイルには端末固有の絶対パスが入るので `.gitignore` 済み。
- DB なし・知識 0 件・許可 project の外・古い schema・例外のときは何も出さずに終わる（DB の移行・書込み・ロックはしない）。
- 外すときは `hook uninstall claude`。誤った知識は `knowledge revoke` で取り消せば次の起動から入らない。

### 毎朝の自動 learn（macOS の launchd）

```sh
cos schedule install --hour 7 --minute 0 --limit 30   # 毎朝 7:00 に learn を30件まで（再実行しても1つだけ）
cos schedule status                                    # 登録の有無・時刻・前回の learn の結果
cos schedule uninstall                                 # 自分の LaunchAgent だけを外す
```

`install` の既定は 7:00・10件です。上の明示例のように `--limit 30` を指定すると、毎朝の自動実行を30件までにできます。

- 登録には許可 project・`review.provider`（none / fake 以外）・実行役のコマンドの PATH が要る。足りなければ設定エラーで何も登録しない。
- 自動実行は `learn` の前に DB の控え（`backups/auto-<日時>.sqlite3` 新しい7個だけ残す）を作る。控えに失敗したら `learn` は動かない。利用上限・予算・失敗で止まった job は次回に続きから再開する。
- Mac が眠っている間は動かず、復帰後に動く見込み（未検証）。出力は `logs/schedule.log`（本文は出ない 1MB 超で先頭を切り詰める）。
- 自動で動く `learn` は、許可 project の会話の要約を毎回確認なしに実行役のサービスへ送る。

