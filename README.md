# Chief of Staff

**AI エージェントへの作業の依頼と 会話から学んだ知識の再利用を 1つの `cos` コマンドで行うツール**

2つの機能で構成

- COS オーケストレーター：依頼を整理して作業エージェントへ渡し 戻った結果を完了条件と照らして報告
- COS Memory：Codex・Claude Code の会話ログを取り込み 知識にして次の作業へ渡す

画面つきの全体像：[`docs/usage.html`](docs/usage.html)（コマンドはこの README の「使い方」）

## 必要なもの

- macOS（毎朝の自動実行は launchd を使用）
- Python 3.11 以上（標準ライブラリだけで動作）
- 使う AI エージェントのいずれか1つ以上：Claude Code・Codex・Pi・Hermes（対応エージェント）
- セッションを開く道具のいずれか1つ：Orca・herdr・ターミナル（`cos start --host here`）（対応ツール）
- 上記以外のエージェント・道具：拡張で足す ベストエフォート（本体の保証外）
- 機能ごとの対応状況（今・予定・未検証）：[`docs/orchestrator/cos-scope-and-packs.md`](docs/orchestrator/cos-scope-and-packs.md) §14

## 導入

1コマンドで公開コマンド `cos` が入り `PYTHONPATH` なしでどこからでも動く（uv がなければ `brew install uv`）。旧 `cos-memory` 実行スクリプトは廃止され、実行時互換性はありません。

```sh
uv tool install /path/to/chief-of-staff              # 通常の導入
uv tool install --editable /path/to/chief-of-staff   # 開発中 リポジトリの変更がそのまま反映
cos --help
```

- uv がない場合：`pipx install [--editable] <パス>` または `python3 -m pip install --user [-e] <パス>`
- 更新：`uv tool install --reinstall <同じパス>`（`--editable` なら不要）
- 既存登録済み hook・launchd は自動変更しません。実登録の切替はオーナー承認後に指定担当が行います。
- 導入しない場合：`bin/cos` を PATH に置く（symlink 可）

## はじめての設定

ルール配置と既存ファイルの移行については [セットアップ](docs/orchestrator/cos-orchestrator-setup.md#共通スコープ個人ルール) を参照してください。

1. 取り込みを許可するプロジェクトのフォルダで `cos`（`cos start` も同じ）を実行
   - 初回は `cos setup` の質問（既定のエージェント・機能ごとの LLM・プロジェクト登録）に答えると 続けてオーケストレーターを開く
   - `~/.cos/config.toml`（既定のエージェント）・`~/.cos/AGENTS.md`（共通ルール）・`~/.cos-memory/`（DB と設定）を作成
   - 今のフォルダを `~/.cos/projects/<slug>.md` と `~/.cos-memory/config.toml` の `[[projects]]` に登録
2. `cos status`：設定と状態を確認 「足りないもの」が「なし」なら完了

- 2回目からの `cos`・`cos start`：設定済みの既定で開く  未管理の配置先 `AGENTS.md` があれば方式の選択が必要で、非対話で未選択なら起動を止める
- 既定を変える：`cos setup` をもう一度（変えた項目だけを書き換え ほかの設定は残す）
- 質問なしで設定する：`cos setup --register`（端末でない場所では `cos` と `cos start` は案内を出して止まる）
- 別のプロジェクトを足す：そのフォルダで `cos`（未登録なら質問せずに登録し ルートに目印 `.cos/project.toml` を作る ホーム直下・一時フォルダは登録しない）
- 間違えて登録した：`cos project list` で確認し `cos project remove <slug>`（学習済みの知識と会話の記録は残る）
- 既存のファイルと登録は上書きしない 何度実行しても同じ登録は増えない
- 許可するプロジェクトが無い間は 取り込みと学習は動かない
- 毎朝の自動学習（`cos schedule install`）と `~/.cos/local/` のスタイルは任意

## 使い方

**作業を頼む**

```sh
cos                # 今のフォルダのプロジェクト用オーケストレーターを開く
cos start --global # 全体用のオーケストレーターを開く
```

開いたチャットに やりたいことを書く  委任・返却・照合は [オーケストレーターの利用手順](docs/orchestrator/cos-orchestrator-setup.md#委任pi-manager-と-orca) に従う  `cos delegate`・`cos collect`・`cos verify` は廃止済み

**全体像を見る**

```sh
cos status   # 機能ごとの LLM・プロジェクトとセッション・定期実行・足りないもの
```

**知識を育てる**

```sh
cos learn --limit 5                            # 会話を取り込み 知識を作る
cos knowledge list                             # 公開中の知識と id
cos knowledge revoke <id> --reason "理由"      # 誤った知識を取り消す
cos knowledge add "文" --project my-project    # 手動で知識を足す
```

**知識を自動で渡す**

```sh
cos hook install claude                               # Claude Code の起動時に知識を渡す
cos schedule install --hour 7 --minute 0 --limit 30   # 毎朝 7:00 に30件まで自動で学習
```

- 自動学習は 許可プロジェクトの会話の要約を確認なしに実行役のサービスへ送る
- 1日のトークン上限（`daily_token_budget`）に達すると止まり 翌日に続きから再開

## 保存先

- `~/.cos/`：オーケストレーターの設定・プロジェクト登録
- `~/.cos-memory/`：知識の DB・設定・ログ・控え
  - 環境変数 `COS_MEMORY_HOME` で変更可（旧名 `AI_COMPANION_HOME` も互換で読む）

## 詳しい資料

- [COS Memory コマンドの詳細](docs/memory/cli-guide.md)：learn の実行役・フック・定期実行の仕様
- [オーケストレーターの初期セットアップ](docs/orchestrator/cos-orchestrator-setup.md)
- [オーケストレーターのルール配置と移行設計](docs/orchestrator/cos-orchestrator-setup.md#共通スコープ個人ルール)

## ライセンス

本プロジェクトは [MIT License](LICENSE) で公開しています。第三者の依存物には、それぞれのライセンスが適用されます（wiki の依存物は [`wiki/package-lock.json`](wiki/package-lock.json) を参照）。

会話木と view の設計は OptChat と pi-optchat を参考にしています。参照版・権利条件・確認範囲は [第三者出典](docs/THIRD-PARTY.md) を参照してください。

## 開発者向け

- 開発規則：[`AGENTS.md`](AGENTS.md)
- 要件・設計の入口：[製品要件](docs/requirements.md)・[COS コマンド要件](docs/orchestrator/cos-command-requirements.md)・[COS コマンド基本設計](docs/orchestrator/cos-command-basic-design.md)
- 統合確認：`./check.sh`
- パッケージ：`cos_command`（公開入口 `cos`）・`cos_memory`（内部実装）・`cos_orchestrator`

製品全体の入口：[要件の概要](docs/requirements.md)（目的・機能・制約・現状）  コマンドの要件：[COS コマンド要件](docs/orchestrator/cos-command-requirements.md)  利用手順と現在の配置：[セットアップ](docs/orchestrator/cos-orchestrator-setup.md)

Memory の仕様書の参照順（上ほど優先。概要は Memory 要件定義書を置き換えない）

1. [Memory 要件定義書](docs/memory/requirements-v1.3.md)（本文 v1.6）
2. [基本設計書](docs/memory/basic-design-v1.0.md)（本文 v1.2）
3. [詳細設計書](docs/memory/detailed-design-v1.0.md)（本文 v1.5）
4. [Design Rationale](docs/memory/design-rationale-v1.3.md)（本文 v1.5 要件定義書の付録Aの正本）

旧設計書とチケットは履歴として残す  新しいオーナー決定と異なる古い記述には新しい決定を優先する

引き継ぎ時の注意

- Hermes Agent は実行時に依存しない コードやプロンプトのコピー・機械的な移植は禁止
- 資料の「確定方針」「推奨案」「要検証」を区別し 推奨案と要検証を確定仕様として扱わない
- herdr イベント・ログ形式・実行環境は 実機確認前に確定仕様として扱わない
