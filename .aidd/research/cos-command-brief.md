# cos コマンド統合の依頼メモ

- 作成：2026-11-28 COS Orchestrator（オーナーとの相談結果）
- 用途：要件定義・基本設計・詳細設計の入力。確定はオーナーが承認した方針、未検証は実装前の確認事項

## 目的

- `python3 -m cos_memory` と `python3 -m cos_orchestrator` を、どこからでも打てる `cos` コマンド1つに統一する
- オーケストレーターの起動・再作成と、エージェントの起動先（ホスト）を `cos` から選べるようにする

## 確定した方針

### コマンド構成

| コマンド | 内容 | 旧コマンド |
| --- | --- | --- |
| `cos` | オーケストレーターを起動（`cos start` と同じ） | `cos_orchestrator start` |
| `cos start [--agent --model --effort --host]` | オーケストレーターを起動 | 同上 |
| `cos restart` | 会話木を更新してから新しいセッションを起動 | なし |
| `cos launch [-- <codex 引数>]` | 知識を渡して作業エージェントを起動 | `cos_memory start` |
| `cos delegate` / `collect` / `verify` | 委任・回収・照合 | `cos_orchestrator` の同名 |
| `cos ct …` | 会話木 | `cos_memory ct` |
| `cos knowledge …`（`reject` を含む） | 知識 | `cos_memory knowledge`・`judge-reject` |
| `cos learn` | 取込から公開まで1回 | `cos_memory learn` |
| `cos log run\|discover\|ingest\|triage\|replay\|hint` | ログの取込 | `cos_memory` の同名 |
| `cos status` | 取込の状況 | `cos_memory status` |
| `cos setup` | config.toml・`cos` の PATH 配置・DB 初期化（未作成時だけ） | `cos_orchestrator setup`・`cos_memory init` |
| `cos project` / `hook` / `schedule` / `skills` / `backup` | 管理 | `cos_memory` の同名 |

- 旧コマンド（`python3 -m cos_memory` / `cos_orchestrator`）は当面そのまま動かす（フック `.claude/settings.local.json`、launchd `dev.chief-of-staff.learn`・`dashboard`、文書が参照中）。廃止は後で判断
- 新規に登録するフック・launchd は `cos` を書く
- `index.md` の案内 `ct view` などを `cos ct view` に直す（現状 `ct` コマンドは存在しない）
- 入口は `bin/cos`（自分の実体パスからリポジトリを割り出し `PYTHONPATH` を設定）と `pyproject.toml` の `cos = …`。振り分けだけの層を作り 既存の `main` を呼ぶ

### 起動と再作成

- 起動時の最初の指示に、未照合の委任（Task Workspace に verify の記録がないもの）の一覧を加える
- 二重起動は止めない。起動ごとに時刻・エージェント・ホストを `~/.cos/state/` に記録し、次の起動時に前回の記録を1行表示してから起動する
- `cos` の起動時に毎回 `cos ct sync` で会話木を更新する。ただし所要時間とモデル呼び出しの有無を確認し、重ければ更新は `cos restart` のときだけにする
- Orca のタブ名の変更や古いタブの扱いは本件の対象外

### ホスト（起動先）

エージェント（pi・claude・codex・hermes）とは別の設定にする。優先順は コマンド指定 > プロジェクトごとの設定 > 用途ごとの既定（`[start] host`・`[delegate] host`）> `[default] host`。既定は orca。

| ホスト | 起動のしかた | start | delegate | 返却の読み取り |
| --- | --- | --- | --- | --- |
| orca | Orca のワークスペースにタブとして起動（現行） | 可 | 可 | `orca agent read` |
| herdr | 設定したワークスペース（既定 `cos`）にタブを作って起動 | 可 | 可 | `herdr agent read` |
| here | いまの端末で CLI を直接起動（SSH 向け Claude は `--remote-control`） | 可 | 不可 | なし |
| background | 端末なしの1回実行（`claude -p`・`codex exec` など） 出力をファイルへ | 不可 | 可 | 保存ファイル |

- ホストごとのアダプターは 起動・読み取り・名前付け の3操作をそろえる
- エージェントの CLI の呼び方（最初の指示の渡し方・1回実行の引数）はエージェントの設定にまとめ、herdr・here・background で共通に使う

## 未検証（設計中に確認）

- Claude Code のオーケストレーター会話が `cos ct sync` で会話木に入るか
- `cos ct sync` の所要時間とモデル呼び出しの有無
- herdr でタブを作りエージェントを起動する手順（`herdr tab` / `pane split` → `herdr agent start` → `herdr agent prompt`）
- pi・hermes の1回実行の引数
- Orca の `--worktree path:~/.cos`（シンボリックリンク）が登録済みの実体パス `/Users/kikki/src/chief-of-staff/.cos` に一致するか

## 利用シナリオ（要約）

- 毎日：オーナーが `cos` で起動し 依頼する。オーケストレーターが `cos ct`・`delegate`・`collect`・`verify` を使う
- 外出先：SSH で `cos start --host here`
- 再作成：`cos restart`（会話木を更新し 未照合の委任を入口に含めて起動）
- 知識の取り消し：`cos knowledge revoke`
- 不調時：`cos status`・`cos log run`
- 直接作業：対象リポジトリで `cos launch`
- 自動：launchd が `cos schedule run` フックが `cos hook context claude`
