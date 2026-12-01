# タスクWorkspaceのコンテキスト契約

**過去のタスク Workspace 設計記録：Hermes から Pi への情報の受け渡し**

この文書の実装状態・コマンド・ファイル配置は当時の記録であり、現行の操作手順ではない。`pi_delegate`・`collect_pi_return`・`verify_return` による委任・回収経路は廃止済み。現在の委任と返却確認は [セットアップと利用](cos-orchestrator-setup.md#委任pi-manager-と-orca) に従う。

> 状態：オーナーとの対話で採用した方針と その方針を具体化した設計案
> 実装状態：タスクmetadata作成・ID指定の再開・Orca管理worktreeの作成（実Orcaで作成と削除を確認）とそこからのPi起動・返却の収集・Hermesの照合結果を合成データで検証  自動監視・実Pi起動のE2E・横断検索は未検証または未実装
> 対象：COS オーケストレーター（Hermes）と作業セッションPiの間  COS Memory の知識DB仕様は変更しない

## 決定済みの境界

- Project：登録されたリポジトリと適用するルールの単位
- Task Workspace：一つの成果物を完成させる作業単位  同じProjectでも別の成果物は別Workspace
- 同一タスク：明示されたタスクID  または前回の継続指示と実質的に同じGoal・Done when・対象を確認できる場合
- 判定保留：リポジトリ名や依頼文の類似だけでは統合せず  新しいWorkspaceを作り関連タスクとして結ぶ
- 継続中のPiセッション：新規起動前に状態と担当範囲を確認し  同じ作業の重複起動を避ける
- Workspaceの作業記録：完了後も保持  再利用可能な恒久知識の正本はProject／Globalの知識DBへ集約
- 横断閲覧：別タスクのOverviewは発見可能  詳細と原ログは依頼との関連性・閲覧権限を確認してから参照
- Overviewの更新担当：Hermesのみ  Piは結果を返し Hermesが検証して反映
- Overviewの更新時点：作成 委任 返却 判断待ち 完了 再開  briefの変更は履歴を残す
- Overviewの鮮度：再開または横断参照の前にPiの状態とリポジトリの現状を照合  確認できない情報は最終確認時点の状態として表示

## 保存場所と初期スキーマ

管理用Workspaceの既定基点は`~/.local/share/chief-of-staff/workspaces`  `XDG_DATA_HOME`があればその下の`chief-of-staff/workspaces`  明示的な`CHIEF_OF_STAFF_WORKSPACE_ROOT`で変更可能  対象リポジトリ内またはGitリポジトリ内を指す配置は作成前に拒否

```text
<workspace-root>/
  <task-id>/
    repo/                    旧方式のGit worktreeの置き場所  現在は空のまま  旧worktreeが残る別名は起動を拒否
    task/index.yaml          タスクID・Project ID・初回brief・対象repoの参照
    task/overview.md         Hermesが更新する短い発見用の投影
    task/changes/            briefの追加・変更履歴
    task/worktrees/<alias>.json  Orca管理worktreeのパス・ブランチ・Orcaのworktree ID
    task/source-changes/<alias>.json  委任時点の登録元の未コミット変更の一覧（worktreeには含まれない）
    task/launch-pending.json  起動前の排他的予約  結果不明時は残して再起動を止める
    task/launches/           PiセッションIDとの対応  内容は最小限
    task/returns/            Piからの返却とHermesによる照合結果
    task/notes/              タスク内の根拠付き作業記録
```

- `index.yaml`：schema_version=1  task_id  project_ids  repos（別名から登録元の絶対パス）  briefのGoal・Context・Constraints・Done when  created_at（UTC）を保存  JSON構文のYAML 1.2サブセットで書き標準ライブラリで読める形にする  初回briefは書き換えない
- `overview.md`：作成時はtask ID・created状態・最終確認は未確認のプレースホルダのみ  将来はHermesが確認したGoal  対象Project  担当セッション  次の一手  未解決事項  根拠への参照  最終確認時刻を表示  詳細本文と秘密情報は載せない
- `returns/`：PiセッションID  Done whenごとの達成・未達・未確認  変更箇所  検証コマンドと結果  残るリスクを記録  Hermesが確認するまで完了扱いにしない
- `notes/`：対象Projectと出所を明記  他Projectへの自動共有をしない  有効な知識として扱うには知識DB側の公開条件を通す
- worktree：`orca worktree create --repo path:<登録元> --name cos-<task-id>-<repo-alias> --branch cos/<task-id>/<repo-alias> --base-branch <登録元HEAD> --no-parent --setup skip`でOrca管理のworktreeを作成  Orcaは自分が作ったworktreeでしかエージェントを起動できないため  `git worktree add`やシンボリックリンクは使わない  作成先はOrcaが決め  返されたパスを`task/worktrees/<alias>.json`（0600）へ記録  登録元の未コミット変更（未追跡を含む）は複写も上書きもせず委任を止めない  委任のたびに`git status --porcelain=v1 --untracked-files=all`の一覧を`task/source-changes/<alias>.json`（毎回置き換え）へ記録し  Piへのプロンプトに「登録元に未コミットの変更があり、このworktreeには含まれない」と一覧を添える  再利用時は記録したパスのトップレベル・ブランチ・Git共通ディレクトリを照合  Orcaが`ok:false`を返したら停止  応答不明は`orca worktree list`で照合するまで停止  `repo/<repo-alias>`に旧方式のworktreeが残る場合は削除を求めて停止

`src/cos_orchestrator/task_workspace.py`の`create_task`はID省略時に新しいIDを発行し  類似した依頼から既存タスクを自動検索しない  `resume_task`はID・Project・対象repo・briefの4要素すべての一致を確認し  元のindexを変更しない  一致しなければ停止しbrief変更の履歴化または別タスク作成を求める  保存先は親ディレクトリのシンボリックリンクを解決してから検証  ファイル権限は初期metadataが0600  ディレクトリが0700

## HermesからPiへの入力

1. タスクの同一性と対象Project・リポジトリを解決
2. 現在の依頼とProjectのルール  初回briefと変更履歴  対象Workspaceの検証済みOverviewを確認
3. 適用範囲が合う公開済み知識だけを必要に応じて取得  出所・版・失効を確認
4. FreshなPiセッションへ4要素のbrief  許可したファイル・差分  必要な知識の要点と出所だけを渡す  過去会話や原JSONLの全文は渡さない
5. Piの返却をDone whenと照合  未確認と判断待ちを区別してOverviewを更新

**以下の2段落は旧実装の記録（実行しない）**

`PYTHONPATH=src python3 -m cos_orchestrator.pi_delegate --workspace <絶対パス> --repo-alias <別名>`は既存タスクのbriefを照合し  該当worktreeでPiを起動  起動直前に`launch-pending.json`を排他的に作成  予約後にも既存セッションを再確認して時間差の並行起動を拒否  成功したセッションIDを`launches/`へ移した後だけ予約を解消  Orcaが`ok:false`を返した場合は起動していないことが確実なので予約を消す  応答不明や起動中断では予約を残しOrcaで照合するまで再起動しない  省略時の従来の現在作業ツリー起動も残す

HermesはPiの終了を確認して`src/cos_orchestrator/task_workspace.py`の`collect_pi_return`で該当セッションを読む  Piの本文は`returns/`の私的なファイルに保存し  Overviewは`awaiting_verification`に留める  HermesがDone whenの根拠を照合して`verify_return`を呼ぶまで完了にしない  この経路は合成Orca応答で検証済み  実Piセッションの自動監視・返却取得と本番E2Eは未検証

## 読み出しと矛盾の扱い

- 指示・ルール：現在のオーナー依頼と対象Projectの有効なルールを確認  低信頼の記録で上書きしない
- 作業状態：Piセッション・対象リポジトリの実測を確認  Overviewだけで完了を断定しない
- 再利用知識：Projectに適用できる公開中の知識DBレコードだけを使用  MemoryとOverviewは探索の手掛かり
- 矛盾：判断が変わる場合は出所と確認時点を示して止める  自動で片方を採用しない
- 深さ：Overviewと関連する短い知識から始め  不足時に作業記録  さらに根拠確認が必要な場合だけ許可範囲のセッション記録・原JSONLを参照
- 失効：完了したWorkspaceを完了表示で保持  無効化した知識は次の検索・配布から除外  古い配布物の更新・取消は検証課題

COS Memory の知識正本・JSONL・派生物の区別は`docs/memory/knowledge-organization.md:11-21`を参照  Globalへの公開条件や失効方式は同製品の既存設計を優先し ここでは変更しない

## 実装前の確認事項

- 複数リポジトリのworktreeをまとめて追加する場合の中断回復・後片付けと  Project登録との照合
- briefの変更履歴  結果不明の起動予約の安全な照合・回復  Overview更新と返却の複数ファイル間の中断回復  Piセッションの自動監視
- 他タスクからのOverview発見範囲  詳細・原ログ参照時の権限確認と監査
- 知識DBの検索APIと配布物の版確認  失効した情報が新規Piセッションへ届かないこと
- 合成データでの同一タスク再開  別タスク分離  異常終了  鮮度喪失  秘匿境界の試験

既存の`AGENTS.md`・`CLAUDE.md`は無断編集しない  不可逆な操作は`AGENTS.md`の防護柵に従う
