# AIDD エージェント設定

## 正本と出力先

役割本文の共通原本はインストール済み `aidd-setup/assets/kit/{.codex/agents,.claude/agents}/<role>`、本repo固有のモデル・effort・tools等の設定正本は `.aidd/config/agents/{codex,claude,pi}/` に置く。既存 `.codex/agents/` と `.claude/agents/` は現在のランタイムdestinationにある実効ファイルであり、正本ではない。設定変更は上記の正本に反映し、必要なら生成物を確認して明示的に適用する。

`.aidd/config/agents/pi/<role>.json` はPi/Orca workerの起動設定で、Orca agent ID `pi`、`openai/` provider prefix付きmodel、effort、返却先Manager、reviewerの `read_only` を明記する。Pi Manager手順は汎用 `aidd-dev` 原本と `aidd-setup/references/adapters.md` のPi＋Orca節、および本設定に従う。

具体的な起動は `python3 .aidd/scripts/aidd-pi-worker.py --role aidd_dev_mid --from <manager-session-handle> --ticket AIDD-123 --worktree id:<repo-id>::<ticket-child-worktree-path> --task-file <brief-file>`。`--role` は4役のいずれか、`--from` はManagerのOrca session handle、task fileは作業指示。`--worktree` は既存のチケット子worktreeを示すselectorとして必須で、空白混入や `current`・`active`・新規worktree指定は拒否する。起動前に `orca worktree show --worktree <selector> --json` で解決し、成功応答、`isMainWorktree` が厳密に `false`、非空 `parentWorktreeId`、`address.worktree` の `identity:wt2:` selectorを確認して、そのidentity selectorを起動へ渡す。現行CLI応答の観測に基づく限定的な確認であり、固定schemaは保証されないため、応答フィールド欠落・型違い・形式不明は起動拒否する。実装者とレビュー担当は同じチケット子worktreeを順番に共有する。Orcaの `--task-title` に `Worker | <チケット> <役割>` を渡し、UI上の表示名指定として検査する。スクリプトはupstream kitの同名 `.claude/agents/<role>.md` 本文とbriefを一時specファイルへ書き、権限 `0600` で保護する。`orca orchestration worker-start --from ... --spec-file <一時spec> --worktree <明示した既存チケット子worktree> --task-title 'Worker | <チケット> <役割>' --agent pi --model <JSONのmodel> --effort <JSONのreasoning_effort>` を実行し、起動コマンドが終了した後に一時ファイルを削除する（失敗時も削除）。workerはFreshで起動し、既存セッション履歴を引き継がず、このspec内の役割本文とbriefを受け取る。JSONの返却先はManagerへのOrca worker完了報告。kit位置は `--kit-root` または `AIDD_SETUP_KIT_ROOT` で明示可能。Orca agent IDや設定・原本が欠けていれば起動前に失敗する。

Reviewerの読み取り専用は起動指示上の制約であり、Orca/Piのtool権限として強制されない。返却はManagerへOrca workerの完了報告で行う。実Orca workerの起動・返却動作は未検証。

## 安全な生成と適用

`python3 .aidd/scripts/setup-agent-config.py --output <空の出力ディレクトリ>` はインストール済み upstream kit本文と `.aidd/config/agents/` の本repo設定を合成し、指定先の `.codex/agents/`・`.claude/agents/` ランタイム形式と `.pi/agents/` worker payloadを出力する。出力先は任意のパスを指定できるが必須で、新規または空のディレクトリに限る（非空の出力先は拒否）。原本kitは `--kit-root <kit-dir>` または `AIDD_SETUP_KIT_ROOT` で指定でき、未指定時は `~/.claude/skills/`、`~/.codex/skills/`、`~/.agents/skills/` 下の `aidd-setup/assets/kit` を順に探す。見つからない・不完全な場合は明確なエラーで終了し、推測で原本を作らない。

これはファイル生成だけを行い、実設定への適用・リンク設置・hookや既存設定の変更は自動実行しない。本番適用時は生成物を確認し、該当ランタイムの個人用destinationへ明示的に適用する。既存destinationが1つでもあれば上書き・削除せず、差分を確認して管理者判断に戻す。

出力形式はClaude Code/Codexの標準agentファイルを意図しているが、各環境の自動発見・実起動は未検証で保証しない。Pi worker payloadもPiの自動発見形式とは限らず、Orca起動担当がJSONを読んで明示的に反映する契約である。
