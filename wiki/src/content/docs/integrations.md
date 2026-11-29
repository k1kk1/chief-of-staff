---
title: 連携
description: サポート範囲・Orca での今の動き・予定のパックと拡張
---

**今は Orca を前提に動き 予定では Orca・herdr などの道具ごとの処理を入れ替えられるパックへ移す 範囲外の道具とエージェントは拡張で足す**

## サポート範囲

**対応エージェントは Claude Code・Codex・Pi・Hermes 対応ツールは Orca・herdr・ターミナル（here）（2026-11-29 オーナー決定）**

- 今：2026-11-29 時点で動く（合成データ・Mock での確認を含む）
- 予定：チケットで作る（AIDD-111〜118・COS-015 の S-1〜S-4）
- 未検証：仕組みの有無・形が未確認 確認まで約束しない

**エージェント × 機能**

| エージェント | 会話の取り込み | 知識の受け渡し | 毎ターンの入口 | 道具（MCP） | 起動 |
| --- | --- | --- | --- | --- | --- |
| Claude Code | 今 | 今（`cos hook install claude`） | 予定（AIDD-114・118） | 予定（AIDD-114） | 今 |
| Codex | 今 | 今（`cos launch`）→ 予定（AIDD-118 の hook） | 予定（AIDD-114） | 予定（AIDD-114） | 今 |
| Pi | 今 | 予定（AIDD-114・118） | 予定（AIDD-114） | 予定（AIDD-114） | 今 |
| Hermes | 今（新しいセッション） | 未検証 | 未検証 | 未検証 | 今（実起動は未検証） |

**ツール × 機能**

| ツール | 起動 | タブ名 | 作業場所 | 返却 |
| --- | --- | --- | --- | --- |
| Orca | 今 → 予定（S-2 で同梱パック） | 今 → 予定（S-2） | 今（`cos delegate`）→ 予定（S-3） | 今（`orchestration send`）→ 予定（S-3 `returns/`） |
| herdr | 未検証（実機未確認） | 未検証 | 未検証 | 予定（S-3 共通形） |
| ターミナル（here） | 今 | 対象外（タブなし） | 今（今のフォルダ） | 予定（S-3 共通形） |

- 実ログでの取込は4種とも未検証（合成ログで確認）
- 正本：リポジトリの `docs/orchestrator/cos-scope-and-packs.md` §14〜§16

## 同梱の対応ツールと拡張（予定 COS-017）

**Orca・herdr・here は本体が保守する同梱分 範囲外は同じ形の拡張で足し 本体の保証外**

| 項目 | エージェント拡張 | ツール拡張 |
| --- | --- | --- |
| 置き場所 | `~/.cos/agents/<名前>/` | `~/.cos/hosts/<名前>/` |
| 見つけ方 | `cos` が実行のたびに `agent.toml` を読む | `cos` が実行のたびに `pack.toml` を読む |
| 必須の能力 | 起動の引数・原ログの読み取り | 起動ルール（`AGENTS.md`）・`pack.toml` |
| 任意の能力 | 入口の導入・MCP の接続 | 起動の補助・タブ名・作業場所の作成・返却の知らせ・`cos status` の行 |
| 共通テスト | `tests.contract.test_agent_ext` | `tests.contract.test_host_ext` |

- 同梱と拡張の違いは保証だけ（置き場所の読み方・能力の宣言・共通テストは同じ）
- `cos status`：「同梱」と「拡張（保証外）」を分けて表示し 拡張の直近の失敗を出す
- 拡張が失敗しても取込・入口・起動は止まらない（その拡張だけを飛ばす）
- 拡張の細部（置き場所・能力名・共通テスト）は推奨案（未承認）

## 今の Orca での動き

```mermaid
flowchart TB
  O[COS Orchestrator 全体 or slug] -->|orca worktree create| WS[子ワークスペース<br>1チケット1つ]
  WS -->|orca agent launch| W[Worker 件名]
  W -->|orca orchestration send| O
```

**子ワークスペース**

- ワーカーは1チケットにつき1つの子ワークスペース（worktree）で作業
- 今の `cos delegate`：Task Workspace と Orca の worktree を作り `orca agent launch` で起動
- 登録元の未コミットの変更は含まれない 必要な変更は委任前にコミット

**タブ名**

- `cos start` がオーケストレーターに `COS Orchestrator | 全体` か `COS Orchestrator | <slug>` を付ける
- 会話木は `COS Orchestrator |` で始まるタブだけを取り込む（今は Claude Code で起動した会話だけ）
- ほかのセッションの例（オーナー）：`Pi Manager N | …`・`Worker | …`

**古いタブ**

- `cos start --new` で開き直したとき 同じ名前の古いタブを付け替える
- 設定：`~/.cos/config.toml` の `[orca]` に `stale_tab = "旧 | {title} {until}まで"`
- 未設定なら付け替えない 古いタブは閉じない

**orchestration send**

- ワーカーは終わったら オーケストレーター宛てに結果を通知

```sh
orca orchestration send --to <宛先> --type status --subject "<件名> の結果" --body-file <file>
```

- 判断が要るときは `--type question` で1問だけ
- 通知や収集だけでは完了扱いにしない 照合で完了を決める

## パック（予定 COS-015）

**1つの道具＝1つのパック `~/.cos/hosts/<名前>/` 入れ替えはフォルダの差し替え**

```mermaid
flowchart LR
  R[共通ルール<br>~/.cos/AGENTS.md] --> P[パックの起動ルール<br>~/.cos/hosts/*/AGENTS.md]
  P --> L[AGENTS.local.md]
```

**Orca パック**

- 子ワークスペースでワーカーを起動（`orca worktree create` → `orca agent launch`）
- タブ名の役割接頭辞
- 開き直し時の古いタブの付け替え
- 返却の追加の届け方：`returns/` に書いた後 `orca orchestration send` で知らせる
- `cos start`：Orca のタブを開いて名前を付ける近道

**herdr パック**

- herdr のペインでワーカーを起動（`herdr pane split` → `agent start` → `agent prompt`）
- 返却は共通形（`returns/`）だけ
- 要検証：herdr 0.9.5 の実機で未確認

**ほかのツール用パックの作り方**

```text
~/.cos/hosts/<名前>/
  AGENTS.md   起動ルール（ワーカーの起動・返却の届け方・タブ名）
  pack.toml   名前・版・必要な CLI・補助コマンドの一覧
  skills/     道具を使う手順のスキル（任意）
  bin/        補助コマンド（任意 決まった処理だけ）
```

- 共通ルールに製品名を書かない
- 委任の約束（4要素・返却の共通形・照合）はパックで上書きしない パックは届け方を足すだけ
- 利用者が作るパックはツール拡張 本体の保証外（[同梱の対応ツールと拡張](#同梱の対応ツールと拡張予定-cos-017)）
- 入れ方：`cos setup --host <名前>`（既存のファイルは残す）
- 外し方：`cos setup --host <名前> --remove`
- 置き場所の細部・ファイル名は推奨案（未承認）

**返却の共通形**

- 置き場所：`<作業フォルダ>/returns/<YYYYMMDD-HHMM>-<件名>.md`（推奨案）
- 中身

```text
結論:
完了条件: 1 済 / 2 済 / 3 未（理由）
ブランチとコミット:
未検証:
オーナーに決めてほしいこと:
```
