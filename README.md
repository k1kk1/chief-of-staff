# Chief of Staff

このリポジトリには、作業の委任・返却確認を行う **COS オーケストレーター** と、記憶を蓄積・還流する **COS Memory** がある。前者の開発は [`COS-001`](.aidd/tickets/COS-001.md) の1件にまとめ、後者の製品開発は [`.aidd/tickets/`](.aidd/README.md) で管理する。**COS マネージャーセッション**は後者の開発を進める親セッションであり、COS オーケストレーターとは別。

開発規則の入口：COS Memory の開発では、`aidd-setup` がこのリポジトリに導入した [`AGENTS.md`](AGENTS.md) を親 Manager・作業担当が読む。キットの原本ではなく、このプロジェクトの固有ルールを含むファイルが正本。COS オーケストレーターの開発は [`.hermes.md`](.hermes.md) と [`COS-001`](.aidd/tickets/COS-001.md)、利用時は [`.cos/AGENTS.md`](.cos/AGENTS.md) に従う。同じ対象の開発時と利用時のルールを分けている。[初期セットアップ](docs/orchestrator/cos-orchestrator-setup.md)はエージェントごとの読込入口を案内する。

Codex / Claude Code の開発ログを取り込み、会話から知識を作成・利用する短命 CLI です。製品・システム仕様は `docs/` の Markdown を参照してください。

COS Memory の Python パッケージは `cos_memory`（CLI コマンドは `cos-memory`）、COS オーケストレーターは `cos_orchestrator` です。既定の保存先は `~/.cos-memory/` で、環境変数 `COS_MEMORY_HOME` で変えられます（旧名の `AI_COMPANION_HOME` も当面は互換として読み、`COS_MEMORY_HOME` を優先します）。

## 実行方法

Python 3.11 以上が必要です。標準ライブラリだけで動作します。リポジトリのルートで、次のコマンドを実行します。

```sh
PYTHONPATH=src python3 -m cos_memory --help
PYTHONPATH=src python3 -m cos_memory init
```

どの場所からでも使える統合コマンド `cos` もあります。`bin/cos` を PATH に置く（symlink 可）か、`pip install -e .` で script `cos` を入れます。`PYTHONPATH` は不要です。

```sh
/path/to/chief-of-staff/bin/cos --help
```

`init` は既定で `~/.cos-memory/` に DB・設定ファイル・秘匿化キーを作成します。生成された `config.toml` を開き、取り込みを許可するプロジェクトの `[[projects]]` のコメントを外して、`id` と `paths` を実際のプロジェクトに合わせます。許可する project が未設定の間は `discover` と `ingest` は実行できません。

```toml
[[projects]]
id = "my-project"
paths = ["~/src/my-project"]
scope = "project"
```

設定後、ログの発見と増分取込を実行します。`run` は両方を順に実行します。

```sh
PYTHONPATH=src python3 -m cos_memory discover
PYTHONPATH=src python3 -m cos_memory ingest
# または
PYTHONPATH=src python3 -m cos_memory run
PYTHONPATH=src python3 -m cos_memory status
```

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
PYTHONPATH=src python3 -m cos_memory learn --limit 5
PYTHONPATH=src python3 -m cos_memory knowledge list   # 公開中の知識と由来の digest
```

応答時間・トークン・件数は `audit_metrics`（`learn` と `learn_run`）に記録します。Pi 1.6.0 の自動再試行は設定ファイルでしか止められず、`learn` はユーザー設定を書き換えないため止めていません（既知の問題）。

## はじめての利用

`cos_memory` は `PYTHONPATH=src python3 -m cos_memory` の略です。

1. `init`：`~/.cos-memory/` に DB・`config.toml`・`redact.key` を作る。
2. `config.toml` を編集する：`[[projects]]` の `id` と `paths` を実際の project に合わせ、`[review]` に `provider = "pi"` を書く（上の設定例）。
3. `learn`：取込・triage のあと選んだ実行役で知識を作る。
4. `knowledge list`：公開された知識と id を確認する。
5. `start codex`：その project の知識を渡して Codex を起動する。
6. 誤りがあれば `knowledge revoke <id> --reason <理由>` で取り消す。

```sh
cos_memory start codex                         # cwd が config の paths 内にある project の知識を渡す
cos_memory start codex --project my-project -- --model gpt-x   # -- の後ろは codex へそのまま渡す
cos_memory start codex --print                 # 渡す内容を表示するだけ（起動しない）
cos_memory knowledge add "文" [--project ID] [--by 作成者] [--note 根拠]   # 手動で知識を公開（300文字まで 秘匿化の対象は拒否）
cos_memory knowledge list [--origin manual|auto]   # 手動 / 自動を表示し 絞り込める
# 自動の知識にモデルが添えた不確かな点は「  未確認: ...」として最大3点・各150文字で list と start codex に出る
cos_memory knowledge revoke <id> --reason "もう当てはまらない"   # 手動の知識にも効く
cos_memory backup [--output PATH]              # DB のコピー（既定は ~/.cos-memory/backups/ 権限 0600 上書きしない）
```

- `start codex` は `codex -c developer_instructions=...` で渡す。利用者の設定・`AGENTS.md`・`CLAUDE.md`・`~/.codex` は書き換えない。知識が 0 件なら何も渡さずに起動する。
- 渡す内容は「利用者の現在の指示とリポジトリの規則が優先する」旨と、各知識の id を含む。
- 取り消した知識は次の `start codex` に含まれず、文と理由が同じ project の次の `learn` の入力に「再提案しない知識」として入る（新しい順に最大 5 件）。

### Claude Code に自動で渡す（SessionStart フック）

```sh
cos_memory hook install claude [--project-dir PATH]     # <project>/.claude/settings.local.json へ追加（既定は cwd 許可 project の中だけ）
cos_memory hook uninstall claude [--project-dir PATH]   # 自分のフックだけを外す
```

- 入れたあとは Claude Code を普段どおり起動するだけで、`startup` / `clear` / `compact` のたびにその project の公開中の知識（新しい順・最大9,000文字）が文脈に加わる。`resume` は保存済みの文脈が再生されるので対象外。
- 入ったかどうかは Claude Code の `/hooks` で確認できる。設定ファイルには端末固有の絶対パスが入るので `.gitignore` 済み。
- DB なし・知識 0 件・許可 project の外・古い schema・例外のときは何も出さずに終わる（DB の移行・書込み・ロックはしない）。
- 外すときは `hook uninstall claude`。誤った知識は `knowledge revoke` で取り消せば次の起動から入らない。

### 毎朝の自動 learn（macOS の launchd）

```sh
cos_memory schedule install --hour 7 --minute 0 --limit 30   # 毎朝 7:00 に learn を30件まで（再実行しても1つだけ）
cos_memory schedule status                                    # 登録の有無・時刻・前回の learn の結果
cos_memory schedule uninstall                                 # 自分の LaunchAgent だけを外す
```

`install` の既定は 7:00・10件です。上の明示例のように `--limit 30` を指定すると、毎朝の自動実行を30件までにできます。

- 登録には許可 project・`review.provider`（none / fake 以外）・実行役のコマンドの PATH が要る。足りなければ設定エラーで何も登録しない。
- 自動実行は `learn` の前に DB の控え（`backups/auto-<日時>.sqlite3` 新しい7個だけ残す）を作る。控えに失敗したら `learn` は動かない。利用上限・予算・失敗で止まった job は次回に続きから再開する。
- Mac が眠っている間は動かず、復帰後に動く見込み（未検証）。出力は `logs/schedule.log`（本文は出ない 1MB 超で先頭を切り詰める）。
- 自動で動く `learn` は、許可 project の会話の要約を毎回確認なしに実行役のサービスへ送る。

開発用の統合確認は `./check.sh` です。

## 仕様書の参照順序

1. [`docs/memory/requirements-v1.3.md`](docs/memory/requirements-v1.3.md) — 目的、確定方針、要件、受け入れ基準。最上位の基準です。
2. [`docs/memory/basic-design-v1.0.md`](docs/memory/basic-design-v1.0.md) — コンポーネント、データ・処理・状態の基本設計です。
3. [`docs/memory/detailed-design-v1.0.md`](docs/memory/detailed-design-v1.0.md) — 実装構成、CLI、データベースなどの詳細設計です。ファイル名は参照互換性のため `v1.0` のままですが、本文の版は v1.5 です。
4. [`docs/memory/design-rationale-v1.3.md`](docs/memory/design-rationale-v1.3.md) — 設計判断の背景とトレードオフです。要件定義書の付録Aにも収録され、付録の正本はこの文書です。

| 文書 | ファイル名の版 | 本文の版 |
|---|---:|---:|
| 要件定義書 | v1.3 | v1.6 |
| 基本設計書 | v1.0 | v1.2 |
| 詳細設計書 | v1.0 | v1.5 |
| Design Rationale | v1.3 | v1.5 |

## 引き継ぎ時の注意

- Hermes Agent は実行時依存先ではありません。処理ロジック・設計思想を参考に独立実装し、コードやプロンプトのコピー・機械的移植は行いません。
- 資料の「確定方針」「推奨案」「要検証」を区別してください。推奨案や未検証事項を確定仕様として扱わないでください。
- herdr イベント、ログ形式、実行環境等は、実機確認前に確定仕様として扱わないでください。
- 詳細設計・実装では、上位要件との整合性と Design Rationale の検証観点を確認してください。
