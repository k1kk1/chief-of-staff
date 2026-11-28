# COS オーケストレーターのセットアップと利用

**Orca の Claude Code チャットを起点に プロジェクトの登録から委任・返却確認まで進める**

- 利用時の共通ルール：`~/.cos/AGENTS.md`（原本は `.cos/AGENTS.md`）
- 対象プロジェクトの開発ルール：そのプロジェクト自身のルール
- COS Memory の Pi Manager：オーケストレーターとは別の役割

## 起動：Orca とタブ名

1. 原本リポジトリの `.cos/` が存在することを確認
2. `~/.cos` が原本リポジトリの `.cos/` を指すことを `readlink ~/.cos` で確認
3. リンクがない新しい端末では `REPO` に原本リポジトリの絶対パスを設定し `ln -s "$REPO/.cos" "$HOME/.cos"` を実行
4. Orca で `~/.cos` を作業場所とする Claude Code チャットを開く
5. タブ名を `COS Orchestrator | …` とし 起動後に表示名を確認
6. `~/.cos/AGENTS.md` と対象プロジェクトの登録を読み 依頼を整理

- 既存のファイル・ディレクトリ・壊れたリンクがある場合：上書きせず内容と参照先を確認
- Claude Code の入口：`.cos/CLAUDE.md` の `@AGENTS.md`
- Hermes の入口：`.cos/.hermes.md` から `AGENTS.md` への相対リンク
- Pi・Codex：利用時の共通ルールを直接参照
- 読込境界：実パスの親にある開発用ルールも読み得るため 各エージェントに投入される全プロンプトが同一とは限らない
- 確認済み（2026-11-28）：`~/.cos` で起動した Claude Code の新規セッションに `.cos/AGENTS.md` が入り、ルートの `AGENTS.md` の本文は入らない
- 未確認：Pi・Codex の新規セッションでの実際のルール読込

## 登録：cos-setup とプロジェクト情報

1. オーケストレーターに `cos-setup` スキルを使うよう依頼
2. `~/.cos/projects/` の既存登録を確認
3. 対象ルートと対象のルールを確認
4. プロジェクト名・絶対パス・委任先・作業ディレクトリ・起動方法・返却方法・変更範囲・承認事項をオーナーと確認
5. 合意内容を `~/.cos/projects/` にプロジェクトごとのファイルとして記録し 読み返す
6. 実作業はオーナーの依頼を受けてから開始

- Chief of Staff の登録：`~/.cos/projects/chief-of-staff.md`（2026-11-28 登録）
- 登録手順の正本：`.cos/skills/cos-setup/SKILL.md`
- 対象プロジェクトのルールを共通ルールへコピーしない

## 委任：Pi Manager と Pi 作業セッション

1. 登録内容と対象の Git 差分を確認し 他の作業との担当重複を避ける
2. Goal・Context・Constraints・Done when を整理
3. 作業に応じた入口を選択し 4要素と変更可能な範囲を渡す
4. 起動後のセッションと役割を確認

**COS Memory の AIDD 開発：Pi Manager**

- 対象リポジトリのルートで `.aidd/scripts/pi-manager.sh` を実行
- 既定の指示は「再開」  引数で別の指示を渡せる
- Manager は `.aidd/README.md` の台帳と対象チケットを使って進行
- この入口を COS オーケストレーターの開発担当と同一視しない

**オーケストレーター開発・単発作業：Pi 作業セッション**

- 対象リポジトリのルートで `PYTHONPATH=src python3 -m cos_orchestrator.pi_delegate --help` を実行し 必須引数を確認
- `--style` に `development`・`review`・`research` のいずれかを指定
- `--goal`・`--context`・`--constraints`・`--done-when` に各要素を指定
- 既存の Task Workspace を使う場合：`--workspace` に既存タスクの絶対パス `--repo-alias` に登録済みリポジトリの別名を指定
- 登録元に未コミットの変更がある場合：委任は止まらない  worktree は登録元の最後のコミットから作られ 未コミットの変更は含まれない  変更の一覧は Task Workspace の `task/source-changes/<別名>.json` とPiへのプロンプトに入る  Pi に必要な変更は委任前にコミット
- Workspace の作成と起動時の条件：`docs/orchestrator/workspace-context-contract.md` を参照
- 起動結果が不明な場合：重複起動せず Orca で既存セッションと予約を確認

## 返却確認：通知・収集・照合

1. 作業担当から `orca orchestration send` でオーケストレーター宛てに結果を通知してもらう  宛先や通知形式は `orca orchestration send --help` で確認
2. Pi の終了と対象セッションを確認
3. 対象リポジトリのルートで `PYTHONPATH=src python3 -m cos_orchestrator.pi_task_return collect --workspace <タスクの絶対パス> --session <セッションID>` を実行
4. 返却・変更・検証結果を各 Done when と照合し 未確認を区別
5. `PYTHONPATH=src python3 -m cos_orchestrator.pi_task_return verify --workspace <タスクの絶対パス> --session <セッションID> --done-when-met <yesまたはno> --evidence <照合根拠>` で照合結果を記録

- `--evidence` は複数回指定可能
- 通知や収集だけでは完了扱いにしない
- 確認済み：Task Workspace 経由の委任から返却までの一巡（2026-11-28 `cos-001-setup-doc`。記録は `.aidd/tickets/COS-001.md`）

## 関連する置き場所

| 場所 | 用途 |
| --- | --- |
| `.aidd/` | COS Memory の開発台帳・チケット・作業記録 |
| `src/cos_memory/` | COS Memory のコード |
| `src/cos_orchestrator/` | COS オーケストレーターのコード |
| `~/.cos-memory/` | COS Memory のデータ |
| `~/.cos-memory/dashboard/` | ダッシュボードの配信データ |

- ダッシュボード：tailnet の `/cos-memory` で配信
- 会話木：Orca のタイトルが `COS Orchestrator |` で始まる認定済みセッションを自動取込  SessionStart の対応記録とタイトル確認が必要
- 会話木の詳細：`docs/memory/conversation-tree-detailed-design.md`
