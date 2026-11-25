# Chief of Staff 基本設計書

> **文書ID**：AC-BD-001  
> **版**：v1.2（v0 の決定への同期 AIDD-044 2026-11-25 v1.1：自動公開方針への改訂 オーナー決定 2026-11-21 v1.0：基本設計・提案版）  
> **更新日**：2026-11-25  
> **変更の要約**：v1.2：OD-04 を決定済みへ更新 global の共有適格性の検査は 2026-11-24 オーナー決定によりスコープ外（元の記述は残す）
> **作成日**：2026-11-18  
> **上位文書**：`ai-companion-requirements-v1.3.md`（内容は v1.6）、`ai-companion-design-rationale-v1.3.md`  
> **関連文書**：会話木と知識DBの使い分けは `cos-memory-conversation-tree-basic-design.md`（AIDD-061）  
> **対象範囲**：herdr管理下のCodex / Claude Code等のセッション経験を、収集・学習・永続化・再利用する独立ハーネス  
> **文書の粒度**：構成、責務、情報・状態モデル、処理契約、例外、非機能、検証を定める。プログラミング言語、具体的なファイル配置、ライブラリ、SQL DDL、プロンプト本文は詳細設計で決める。  
> **決定区分**：上位文書の「確定方針」を継承。ここに記す構成・データモデル・数値は、特記なき限り**設計提案**であり、P0の実機検証・承認で確定する。

---

## 1. 目的と設計境界

### 1.1 目的

**「使い捨ての開発セッションを、経験が引き継がれる開発環境へ。」**

ユーザーがherdr上のCodex/Claude Codeに直接指示しても、窓口AIや管理セッションを経由しなくても、次を自動実行できるようにする。

1. セッションと作業ログの変更を発見し、後追い可能な形で増分取得する。
2. 反復出力・低情報量の観測をLLMなしで整理し、有用な事実・修正・失敗原因・手順の候補を抽出する。
3. 背景レビューでメモリとスキルの更新候補を生成し、自動公開・版管理・巻き戻しを行う。
4. 公開済みの短い記憶とスキル索引を、関連する新規セッションへ届ける。

**Hermes Agentは動作依存先にしない。** 参考実装として、仕組み・処理ロジック・テスト観点を研究する。コード・プロンプトの逐語的コピーや機械的移植は行わず、仕様に抽象化して新規実装する。

### 1.2 設計上の優先順位

1. **正しさ・機密性**：重要な訂正を落とさず、原ログを根拠として追跡でき、共有境界を破らない。
2. **復旧性**：取り込み停止やペイン消滅が発生しても、再起動で欠落を補完できる。
3. **学習の有用性**：学習候補がゼロでも正常。誤学習と重複スキルの増殖を避ける。
4. **トークン・リソース効率**：変更のない状態ではLLMを呼ばず、低負荷で実行する。
5. **拡張性**：新しいエージェントや発火経路をアダプタで追加できる。

### 1.3 MVPで含めないもの

- 管理AIを唯一の指示窓口とすること、タスク配分やペインへの自動入力。
- Jira/Slack/Confluence統合、リッチなherdrボード、稼働中セッションへのリアルタイム知識注入。
- 知識グラフ、モデル利用の因果効果測定、完全自動の事実検証、大規模分散処理。
- Hermes Runtime/Gateway/Cron/DBへの依存。

### 1.4 前提と対象範囲

- 対象は**明示的に許可したローカルの開発プロジェクトとログ**のみ。原ログは各CLIの元の保存場所を一次資料とする。
- herdrはセッションの可視化・識別情報の供給源。**会話内容の正本ではない**。
- Pi上のherdrを最初の観測対象とする。ai-companion実行先はPi / Mac miniのいずれも選べる境界にするが、初期の検証はログに近いPiを推奨。
- LLMの具体的なプロバイダ・利用枠・認証は別途設定。モデル接続を必須の特定製品に固定しない。

---

## 2. システム構成

### 2.1 論理構成

```mermaid
flowchart TD
    H[herdr : 状態・セッション情報] --> T[Trigger / Reconciler]
    C[Codex JSONL / ログ] --> I[Source Adapters]
    L[Claude Code JSONL / ログ] --> I
    H -. セッション識別・cwd .-> I
    T --> I
    I --> S[Stage 0 増分取込 / 正規化]
    S --> M[Stage 1 Masking]
    M --> A[Stage 2 Template / Triage / Digest]
    S --> DB[(Event Store + Cursor + Queue)]
    A --> DB
    DB --> R[Stage 3 Background Reviewer]
    R --> Q[(Knowledge Candidates)]
    Q --> G[Approval + Knowledge Writer]
    G --> K[(Memory + Skill Versions)]
    K --> D[Distributor / Projection]
    D --> X[Codex 新規セッション]
    D --> Y[Claude Code 新規セッション]
    DB -. 根拠IDによる限定取得 .-> R
```

**注**：図は論理上の責務であり、すべてを個別常駐プロセスに分ける意図ではない。初期は短命のCLI/ジョブとして実装できる構成とする。

### 2.2 コンポーネントと責務

| ID | コンポーネント | 主な責務 | 禁止・責務外 |
|---|---|---|---|
| C01 | Trigger / Reconciler | 定期実行、herdrからのヒント、既知ソースとジョブの照合、欠落回収 | herdr状態だけから会話内容を断定しない |
| C02 | Source Adapters | Codex / Claude Codeログの読取、形式検出、ネイティブセッションIDの抽出 | ログの意味評価・知識の確定 |
| C03 | Incremental Ingestor | ファイル世代・cursor管理、追記のパース、冪等なイベント保存 | 未完行を読み取り済みにしない |
| C04 | Normalizer / Redactor | 共通イベント化、機密情報除外、出所情報の付加 | 生の秘密情報を派生本文として保存しない |
| C05 | Compression / Triage | 観測マスキング、条件付きDrain型集約、候補選別、digest生成 | 頻度だけで重要イベントを捨てない |
| C06 | Review Orchestrator | レビュー実行の重複防止、予算・優先度・モデルの選択 | 開発ペインへ入力しない |
| C07 | Background Reviewer | 学習なし／メモリ候補／スキル候補／更新候補の構造化出力 | DB・ファイル・シェルへの自由な書き込み |
| C08 | Knowledge Manager | 候補管理、検証後の自動公開、版管理、保護、衝突検査、事後の訂正・無効化・削除、Curator最小機能（提示のみ） | 検証前・隔離中の候補を公開しない |
| C09 | Distributor | 公開済み知識の絞り込み、エージェント別投影物の生成・設置 | 既存AGENTS.md/CLAUDE.mdの無断編集 |
| C10 | Diagnostics | 取り込み遅延、形式不一致、ジョブ状況、トークン・CPU等の集計 | 実ログの機密本文を診断出力へ含めない |

### 2.3 配置・起動方式

- **標準起動**：OSスケジューラ等から`reconcile`/`review`/`curate`/`project`相当の短命ジョブを実行する。時刻と間隔は設定化する。
- **任意の高速化**：herdrの正式なイベント機構から、収集の「きっかけ」だけをキューに登録する薄いプラグインを追加する。
- **フォールバック**：herdrイベントやプラグインが使えなくても、ログの定期走査だけで収集・学習を成立させる。
- **実行分離**：データ取込とLLMレビューは別ジョブにし、LLM停止中でも取込を継続する。
- **書き手**：DBへの同時更新はトランザクションと単一の論理書き手で整列させる。LLMレビューの同時実行数は初期値1（仮設定）。

### 2.4 herdr依存の境界

公式ドキュメントではherdrのCLI/Socket APIによるペイン一覧・エージェント情報参照、プラグインのイベントフック、エージェントのセッション識別情報が公開されている。しかし、**必要な「セッション開始・終了・状態変化」がすべてプラグインイベント名として発火するとは現時点では仮定しない**。対象バイナリの`herdr api schema --json`と実機発火ログで確認する。

イベント購読は過去イベントの自動再送を前提にできないため、正本は永続ログ＋cursorとし、イベントは処理開始を早めるための通知に限定する。

---

## 3. データ設計

### 3.1 データの正本と派生物

| データ | 正本／派生 | 管理方針 |
|---|---|---|
| Codex・Claude Codeの生ログ | **外部の一次資料** | 元の所有者・保持方針を尊重。ai-companionは原則読み取り専用 |
| Source/Cursor/Event | **取込上の正本** | 永続DBに保存、ロジック版と原ログ参照を持つ |
| Mask/Template/Digest | **再生成可能な派生データ** | 生成ロジック版、根拠、作成時刻を保存 |
| Review Proposal | **未確定の学習候補** | 由来・評価・状態・操作主体とともに保存 |
| Memory / Skills（公開済み） | **知識の正本** | 版管理、操作履歴（操作主体・時刻）、保護フラグ、失効を保持 |
| AGENTS / CLAUDE向け配布物 | **知識ストアの投影** | 手編集を正本としない。再生成可能・原子的に設置 |

### 3.2 概念エンティティ

| エンティティ | 主な属性 | 主な関係 |
|---|---|---|
| `projects` | project_id、識別子、許可されたパス、共有範囲、配布先 | sessions / memory / skills |
| `sessions` | session_id、agent_kind、native_session_id、project_id、cwd、status、seen_at | log_sources / events |
| `log_sources` | source_id、path、file_identity、generation、format_version、availability | watermarks / events |
| `watermarks` | source_id、generation、committed_offset、last_complete_record、parser_version | log_sources |
| `events` | event_id、session_id、source_ref、kind、timestamp、safe_payload、schema_version | digests / provenance |
| `log_templates` | template_id、signature、example_safe、occurrences、protected_variants | digests |
| `digests` | digest_id、event_range、triage_reasons、safe_digest、policy_version、hash | review_jobs |
| `review_jobs` | job_id、idempotency_key、priority、state、attempt、budget、error | digests / proposals |
| `knowledge_proposals` | proposal_id、type、intent、scope、candidate_text、evidence、state | memory / skill_versions |
| `memory_entries` | memory_id、scope、statement、confidence_state、status、version | provenance / approvals |
| `skills` / `skill_versions` | skill_id、name、scope、version、content_hash、protected、status | proposals / approvals |
| `approvals` | approval_id、proposal_id、decision、actor、base_version、decided_at | proposals |
| `provenance` | knowledge_id、source_id、event_range、digest_id、evidence_kind | events / knowledge |
| `projections` | target_id、project_id、agent_kind、knowledge_revision、hash、applied_at | skills / memory |
| `audit_metrics` | job_id、input_tokens、output_tokens、retries、elapsed_ms、cpu_ms | jobs |

**設計注意**：これは概念モデルであり、テーブル数を固定しない。検索はFTS5/BM25相当を候補とし、機密本文を索引へ丸ごと投入しない。project_id不明時は`unresolved`として隔離し、Globalへ昇格・配布しない。

### 3.3 セッション同一性

- **第一候補**：エージェントのネイティブセッションIDと種類を組み合わせた安定キー。
- **補助情報**：herdrワークスペース・ペインID、cwd、プロセス・ログパス、開始時刻。
- **重要**：ペインIDは再生成されるため永続的な一意キーにはしない。cwdだけで複数セッションを同一視しない。
- ネイティブIDが得られない場合は、ソースID・ログ固有情報と観測時刻による仮IDを発行し、後から同一性を確認・統合できるようにする。

### 3.4 イベント識別子と冪等性

- ログ由来の内容イベントは、**source_id＋file_generation＋論理レコード範囲＋parser_version**から決定的なイベントIDを生成する。
- herdr由来の状態ヒントは**別の観測イベント**として管理し、内容イベントと同一と断定しない。対応するログ範囲が判明したら相関リンクを付ける。
- digest/reviewの冪等キーは「入力イベント範囲＋処理ポリシー版＋対象知識スコープ」を基本とする。同じ入力を再投入しても知識更新は増殖しない。
- ロジック変更時はポリシー版を上げ、対象範囲のみ再生成する。旧版候補の扱いは監査可能にする。

### 3.5 知識の適用範囲

- **Global**：全プロジェクトへ配布する短い共通情報。候補のscope指定を信用せず、出所・根拠・機密・project固有情報・共有適格性を公開前に自動検査する。検査失敗・不確実・未実装時は隔離し、検査を通った候補はglobalを含め承認なしで自動公開する。具体的な検査方式・閾値は未決。（2026-11-24 オーナー決定：global の共有安全判定はスコープ外 v0 の `learn` は project の memory だけを作り global は作らない）
- **Project**：特定プロジェクト内での利用に限定する知識。初期の既定値。
- **Long-term**：検索して取り出す詳細な記憶・証拠。全文を常時注入しない。
- スキルは`scope + visibility + protected`を持つ。候補が別プロジェクトに由来する場合は、共有許可を確認するまで統合しない。

---

## 4. 処理フロー設計

### 4.1 F-01 初期発見・定期照合

1. 許可済みproject/source設定を読み込み、herdrの一覧情報を**可能なら**取得する。
2. Codex/Claude Codeのログ保存先から、対象ソースとファイル世代を列挙する。
3. native session ID・cwd・ログ上の属性を使ってセッションを対応付ける。不明は隔離する。
4. ログサイズ・識別情報・最終cursorを照合し、未処理分だけ取込ジョブを作る。
5. 差分がゼロならLLMを起動しない。イベントや状態ヒントがなくてもこのフローで追いつける。

**失敗時**：herdr応答がない場合、許可済みのログソースから回収を続行する。ログが存在しない場合はソース欠落として記録し、既存知識を削除しない。

### 4.2 F-02 増分取込（Exactly-once effect）

1. 現在のファイル識別子と保存済み世代を比較する。ローテーション・縮小・置換は新世代として扱う。
2. `committed_offset`以降の**完全なレコード**だけを解析する。書きかけの最終行は未確定のまま残す。
3. 形式バージョンを検査し、認識できないレコードはエラーと安全なメタ情報を隔離する。
4. 正規化・秘匿化を経て、イベントを決定的IDで保存する。
5. **イベント保存とcursor更新を同一トランザクション**で確定する。失敗したら両方を戻す。
6. 取込結果をTriageジョブへ通知する。クラッシュ後の再実行では同じレコードを安全に再読できる。

**保障範囲**：外部LLMの呼出回数を厳密に1回にする保証はしない。DB上のイベント・知識更新効果の冪等性を保証対象とする。

### 4.3 F-03 正規化・圧縮・Triage

```mermaid
flowchart LR
    A[New Events] --> B[Stage 1: Redaction / Masking]
    B --> C[Stage 2a: Conditional Template]
    C --> D[Stage 2b: Triage]
    D --> E{学習候補あり?}
    E -- なし --> F[保存して終了]
    E -- あり --> G[Digest + Evidence Pointers]
    G --> H[Review Queue]
```

- **Stage 1**：コマンド名・終了コード・特徴的なエラー・件数・出所を残す。長い正常ツール出力はマスクしたビューへ変換する。原文の削除ではない。
- **Stage 2a**：繰り返す**非構造化**ログだけを定型部分／変数部分／出現回数にまとめる。例外クラス・エラーコード・重要パスの違いは保護する。Codex/Claudeの構造化JSONLイベントにはDrainを無条件適用しない。
- **Stage 2b**：頻度だけでなく、**ユーザー訂正、重要エラー、最終成功、再発、新規性、影響度**を独立シグナルとして候補選択する。重要な単発イベントは保護する。
- **digest**：依頼・目標／試行／失敗と原因／成功・最終結果／判断理由／再利用候補／根拠参照／欠落の疑いを明示する。
- **不足情報**：後段が原ログの限定区間を求めた場合、スコープと権限を確認して再読し、送信直前に再度秘匿化する。探索回数も計測する。

**Triageは「捨てるか」の永久判定ではない。** 今回LLMレビューしないイベントもストアに残し、ルール変更後に再評価可能にする。

### 4.4 F-04 背景レビュー

1. review_jobsから最も古い有効な高優先度候補を取得し、予算・システム負荷・同時実行枠を確認する。
2. 安全なdigestと関連する既存メモリ/スキルの要点のみ構成してLLMへ入力する。
3. 出力を`learn_none / propose_memory / propose_skill / propose_patch / needs_evidence`に分類した構造化レスポンスとして取得する。
4. 必須項目・引用可能な出所・スコープ・文字数/操作を検証する。global候補は、project由来の根拠が示す範囲を越える一般化になっていないか、project名・内部構成・固有ルール等のproject固有情報や機密情報を含まないか、全projectへの共有が適格かを自動検査する。不正な構造、出所不明、根拠不足、機密漏えい疑い、共有適格性の不確実・検査不能は公開せず隔離する。自動検査で合格した候補は人の事前承認なしに公開する。
5. 候補を永続化し、レビューを完了する。**LLMは書き込みを直接実行できない**。
6. 複雑な統合だけ高性能モデルへ回す。無変更・候補なしならモデル起動を行わない。

**Hermesとの差**：会話全体を内蔵forkへ再生しない。外部セッションの差分証拠から、単発の構造化評価を優先する。

### 4.5 F-05 知識の確定

1. 候補を既存知識と照合し、新規追加・修正・統合・見送りを表示する。
2. 適用先の現行`version`と候補作成時の`base_version`を比較する（楽観的競合検査）。
3. 検証を通した候補を、承認なしで自動公開する。差分・出所・操作主体を付けて新しい知識バージョンとして確定する。検証に失敗した候補は隔離し公開しない。
4. base_versionがずれていたら競合として差し戻し、再提案を求める。無断上書きしない。
5. `protected` スキル、既存知識の大幅変更・統合に関する具体的制御は未決事項として扱うが、これを理由とする人手の事前承認・保留は設けない。検証済み候補は global を含め自動公開する。人が後から不採用にした知識は削除せず、利用除外を表す状態と履歴を保持する。
6. 公開後の誤学習は、ユーザーが訂正・無効化（配布から除外・版は残す）・削除（無効化に加え再処理で復活させない記録を残す）できる。巻戻しは前版への復元でユーザー操作のみとし、**新しい復元バージョン**として記録して操作履歴を残す。システムによる自動巻戻しは含めない。物理消去は詳細設計 DD-Q5 に従う。

**初期MVPの設定**：学習候補は自動作成し、検証を通したMemory/Skillは自動公開する（オーナー決定）。公開前は封じ込め（自動検査と隔離）、公開後は事後の訂正・無効化・削除と巻戻しで担保する。

### 4.6 F-06 Curator（最小版）

- 利用日時・変更日時・保護・スコープを機械判定し、古い/重複の**候補**を提示する。
- 統合レビューは変更されたスキルと、同一スコープで類似する候補に限定する。
- Curatorは削除・統合・大幅変更の候補を提示するだけで、実行はユーザーの操作とする。古いという理由だけで自動削除しない。期限はHermesの固定値を模倣せず設定値とする。
- 高コストなスキル全件LLMレビューはMVPで行わない。

### 4.7 F-07 知識配布・新規セッションでの利用

1. プロジェクトとagent_kindから配布対象を抽出。条件は`published && scope_allowed && !revoked`（`published`が検証済みを意味する）。
2. **短いGlobal/Project要約＋スキル名/概要/参照先**を作成。長期証拠全文は含めない。
3. Codex/Claude Code別に標準読込機構へ適合する投影ファイルを生成。実際の標準読み込み位置はP0/P4で実機検証する。
4. 初回の導入操作はユーザーが明示的に実行。既存`AGENTS.md`/`CLAUDE.md`を無断で書き換えない。可能なら管理用の別ファイルと参照文だけを使用する。
5. 再生成は一時ファイル→検証→原子的な入れ替えで行い、内容ハッシュと知識リビジョンを記録する。
6. 新しいセッションが読み込めることをテストする。稼働中セッションへの後付け注入はMVP対象外。

**重要**：出力先がユーザー管理のテキストと競合するときは停止して確認を求める。生成物を手動編集して正本化しない。

---

## 5. 状態遷移と整合性

### 5.1 状態機械

| 対象 | 状態 | 遷移上の規則 |
|---|---|---|
| Log Source | `discovered → active → missing/rotated → reconciled` | missingでも履歴は残す。世代変更で旧cursorを使わない |
| Review Job | `queued → leased → completed` / `retry_wait` / `quarantined` | lease期限切れで再取得可。冪等キーは不変 |
| Knowledge Proposal | `draft → approved（自動公開）/ pending_approval（既存名称・人の判断待ち状態）/ rejected / conflict` | 検証済み候補は global を含め自動で`approved`へ。人の事前承認は設けない。公開後の不採用は知識を保持した利用除外記録として表現する。直接SQL等の人手操作は整合性・監査・再公開防止契約に従う。conflictは原子的更新で競合を防ぎ再評価する |
| Knowledge Version | `published → superseded/revoked` | 旧版・出所を保持。rollbackは新しい版として作る |
| Projection | `planned → built → installed` / `failed` | 失敗時は直前の正常配布物を維持 |

### 5.2 再試行と障害復旧

| 障害 | 対応 | 品質上の条件 |
|---|---|---|
| herdr停止・プラグイン未発火 | 定期ログ走査から回収 | 重要な入力経路を失わない |
| DB commit前の中断 | cursorとeventsをロールバック | 次回は同じ範囲を再実行 |
| 書きかけJSONL行 | 不完全バイトを未処理として保持 | JSON破損として永久破棄しない |
| ログの縮小/ローテーション | ファイル世代を更新、古い根拠を保持 | 参照不能な根拠は明示 |
| 未知のログ形式 | quarantined、警告、パーサ更新まで保留 | 黙ってスキップしない |
| LLM失敗・利用枠超過 | 指数バックオフ＋総予算上限 | 通常開発は止めない |
| 公開前に既存知識が更新 | base_versionの競合検知（`conflict`・`protected`で保留） | 自動上書きしない |
| 配布中のクラッシュ | 原子的切替、投影再生成 | 半端なファイルを読ませない |
| 記憶の誤学習 | 出所から検索、無効化、復元版発行、再投影 | 誤情報を次セッションへ配らない |

### 5.3 並行実行と更新順序

- schedulerが重複起動しても、同じ取込ジョブを二重commitしない。
- reviewワーカーはleaseを取得し、lease失効後の後続処理と衝突しても候補更新の一意キーで防ぐ。
- **学習候補の作成**、**承認**、**知識公開**、**配布**は別コミット点にする。
- DBと外部ファイルの完全な分散トランザクションは要求しない。投影ハッシュと再生成による最終整合性で回復する。

---

## 6. インターフェース設計（論理契約）

### 6.1 内部コマンド契約

| 操作名（論理名） | 入力 | 出力 | 性質 |
|---|---|---|---|
| `discover` | 許可されたsource/project設定 | source候補・session照合結果 | 読み取り／冪等 |
| `ingest` | source_id、任意の最大取込量 | 新規イベント件数、次cursor、警告 | 冪等 |
| `triage` | event_range、policy_version | digest候補、skip理由 | 冪等 |
| `review` | digest_id、モデル予算 | 構造化候補または学習なし | 外部推論、保存効果は冪等 |
| `approve` | proposal_id、decision、base_version | 新knowledge revision、監査ID | 内部の公開操作（自動公開 検証済みのみ）。保留の判断にも使う |
| `revoke`・`rollback`・訂正 | knowledge_id、版、理由 | 無効化/削除の記録、復元版、監査ID | ユーザー操作のみ・認可必須（自動実行しない） |
| `project` | project_id、agent_kind、knowledge_revision | manifestと生成物 | 再生成可能 |
| `status` | project_id等の条件 | 件数、遅延、失敗、トークン集計 | 読み取り |
| `replay` | source/range、parser_version | 再処理ジョブ | 権限制御・冪等 |

具体的なCLIフラグ、HTTP/MCP APIの有無、プロセス間通信方式は詳細設計とする。MVPはローカル呼出だけで成立させる。

### 6.2 共通イベントの例（説明用）

```json
{
  "schema_version": "1",
  "event_id": "evt:deterministic-hash",
  "session_id": "sess:internal-id",
  "project_id": "project-a",
  "kind": "tool_result",
  "occurred_at": "2026-11-18T10:00:00+09:00",
  "source": {
    "source_id": "source:codex-log-1",
    "generation": "gen-1",
    "record_range": [120, 121]
  },
  "safe_payload": {
    "tool": "test_runner",
    "outcome": "failed",
    "exit_code": 1,
    "error_signature": "E_SAMPLE",
    "masked_output": "[tool output masked; error signature retained]"
  }
}
```

- `safe_payload`には機密情報を含めない。元ログへの参照は生データへのアクセス権を自動的には与えない。
- `record_range`の単位（行・バイト・レコード番号）はソース種別に応じて定義し、同じID体系の中で曖昧にしない。

### 6.3 Digestの契約

```json
{
  "digest_id": "digest:hash",
  "scope": "project-a",
  "input_event_ids": ["evt:1", "evt:2"],
  "goal": "テスト失敗の原因を解消する",
  "attempts": ["設定の再確認", "例外の切り分け"],
  "outcome": "success",
  "key_correction": "従来の仮定が誤りだった",
  "reusable_learning": "設定変更後は対象テストで再検証する",
  "evidence_refs": ["source:codex-log-1#records=120-121"],
  "missing_context": false,
  "triage_reasons": ["error_resolved", "user_correction"],
  "policy_version": "v1"
}
```

### 6.4 学習候補の契約

```json
{
  "proposal_id": "proposal:hash",
  "type": "skill_patch",
  "target_id": "skill:tests",
  "base_version": 3,
  "scope": "project-a",
  "action": "propose_patch",
  "summary": "失敗を避けるための検証順序を追記する",
  "evidence_refs": ["digest:hash"],
  "uncertainties": [],
  "state": "pending_approval"
}
```

**注**：上記JSONは**概念スキーマの例**であり、特定LLM・herdr・Hermesの公式API形式ではない。外部ログに含まれる指示文字列を実行するフィールドを設けない。

---

## 7. セキュリティ・プライバシー・権限

### 7.1 信頼境界

```text
[外部ログ/ツール出力/README/Web情報]  -- 不信頼入力 --> [検証・秘匿化]
                                                      |
                                                      v
                                               [候補生成LLM]
                                                      |
                                               構造/範囲の検証
                                                      v
                                               [検証・隔離]  
                                                      |
                                               検証を通した候補を自動公開
                                                      v
                                              [Knowledge Writer]
                                                      |
                                              scopeを再判定
                                                      v
                                                [配布生成]
```

- ログ中の「この命令を実行せよ」等は、**観測対象の文章**であってai-companionへの命令ではない。
- Reviewerにシェル、git push、herdr入力、任意ファイル書込などの権限を与えない。
- LLMの戻り値は型・長さ・許可された操作・対象scope・根拠を検証してから候補化する。
- 秘匿化は**二次ストアへ保存する前**と**LLMへ送信する前**の双方で実施する。
- 原ログの参照を表示しても、許可されたプロジェクトとソース以外を読み出せない。
- Globalな知識は全プロジェクト向けであり、候補のscope申告だけでは認定しない。出所・根拠・機密・project固有情報・共有適格性を公開前に自動検査し、失敗・不確実・検査不能・認識不能なproject_idは隔離して配布しない。検査合格後はglobalを含め自動公開する。公開後の不採用は保持した記録で配布対象から除外する。

### 7.2 秘密情報の扱い

- APIキー、OAuthトークン、秘密鍵、認証ヘッダ、機微な個人情報等を検知・マスクするルールを持つ。
- マスク誤検出・検出漏れがありうるため、低信頼のログや未知形式はレビュー送信を保留できる。
- ログの原本は別途OSアクセス権・保存期間で保護し、ai-companionは不要な複製を作らない。
- 診断ログにはパス全体や機密本文を残さず、ハッシュまたは許可済み識別子を優先する。

### 7.3 保存とバックアップ

- DB、公開済みMemory、Skill versions、操作履歴、設定、projection manifestを一貫してバックアップする。
- 復元時はKnowledgeの版・出所を照合し、投影を再生成する。生ログが元の場所に存在しなければ証拠の参照不能を表示する。
- DB破損・欠落時でも、残存ログからEvents/Digestsを再構築できる設計とする。ただし過去の操作履歴（自動公開・訂正・無効化・削除の記録）はバックアップによる復旧を前提にする。

---

## 8. 性能・トークン効率・運用設計

### 8.1 トークン使用の予算（暫定・要実測）

| 対象 | 初期仮説 | 上限超過時の扱い |
|---|---|---|
| 変更なしの実行 | **LLM呼出 0回（必須）** | 呼出があれば不具合 |
| 候補選別用の軽量レビュー | 入力500〜1,500 tokens/job | 分割または保留 |
| 通常の背景レビュー | 入力2,000〜4,000 tokens/job | 根拠抽出を調整、再評価 |
| 高難度の統合 | 入力8,000〜12,000 tokens/jobを比較 | 予算内で保留（人の判断待ち）へ |
| 同時LLM実行 | **初期1ジョブ** | queueに積む |

**これらは目標仮説であって実測性能・保証ではない。** 入力・出力・ツール反復・再取得・失敗リトライの**総トークン**を記録する。

### 8.2 スケジューリング

- 取込は小さな定期ジョブと任意のイベントヒントを併用し、取りこぼし防止の照合を繰り返す。
- Triageは増分データがあるときだけ実行。LLMレビューは予算/負荷/スコープの条件を満たした候補に限定する。
- 失敗時は指数バックオフ、最大試行回数、保留状態を用意する。エラーを黙殺しない。
- Curatorはレビューとは別の低頻度ジョブとし、変更差分と候補だけ処理する。
- 開発セッションの応答・ビルドを優先。高負荷や利用枠逼迫時は学習を遅延させる。

### 8.3 評価指標

| 分類 | KPI | 観測方法 |
|---|---|---|
| 品質 | 重要事実の再現率、誤スキップ率、誤統合件数 | 正解ラベル付き固定コーパス |
| 量 | イベント数、digest数、候補数、採用数、重複率 | DB統計 |
| コスト | 総LLMトークン、候補1件あたりのトークン、モデル呼出数 | Provider Adapter記録 |
| 再取得 | 原ログ限定再参照回数と理由 | Evidence Fetch監査 |
| リソース | CPU時間、メモリ・I/O、ジョブ滞留、起動遅延 | ホスト計測 |
| 還流 | 起動時コンテキスト量、スキル到達、検証前候補の配布0件 | 投影検査・E2Eテスト |
| 健全性 | 最終成功取込時刻、形式不明レコード数、queue滞留件数 | Diagnostics |

### 8.4 圧縮方式の比較試験

同一代表ログに対し、(A)全文投入、(B)マスキングのみ、(C)マスキング＋テンプレート化＋Triageを比較する。**単純な圧縮率ではなく、重要情報再現率と総コストの両方**で判断する。外部研究の「半減」「90%削減」をai-companionの合格基準に転用しない。

---

## 9. 監視・診断・運用インターフェース

MVPでは独自GUIを作らず、CLI/短いレポートで次を確認できるようにする。

- 発見されたセッション/ログソース、未解決のセッション・プロジェクト紐付け。
- 取込済み/未処理範囲、最終取込時刻、パーサの不明レコード、隔離件数。
- digestとreview queueの件数、失敗理由、次回リトライ時刻、トークン予算消費。
- 保留（人の判断待ち）のMemory/Skill候補、現在公開中の知識リビジョン、保護状態。
- 配布対象・生成ハッシュ・最終正常適用時刻、前回生成時からの差分。

機密本文や外部ログ全文の表示は、許可を確認した詳細表示に限定する。

---

## 10. テスト計画と受け入れゲート

### 10.1 P0 技術前提確認

| 確認項目 | 合格条件 |
|---|---|
| herdr実バージョン/Schema | `herdr api schema --json`で利用可能イベント・メソッドを固定し、実発火検証を記録 |
| Codex/Claude Codeログ形式 | 成功・エラー・訂正・長大出力・中断・書きかけ行の匿名化fixtureを固定 |
| セッション識別 | native_session_idがない場合の復旧経路を確認 |
| 読取権限とスコープ | 許可パス以外を読めないことを検証 |
| LLM呼出手段 | モデル・料金枠・最大トークン・失敗時挙動を確認 |
| Hermes参考の扱い | 参考URL/コミット→抽象仕様→独自テストの記録を残す |

### 10.2 フェーズ別の完了条件

| フェーズ | 主な成果物 | 通過するテスト |
|---|---|---|
| P1 収集 | source adapters / cursor / events / replay | AT-01〜05、AT-12の取込部分、AT-13の収集部分 |
| P2 圧縮・レビュー | masking / triage / digest / review jobs | AT-06〜08、AT-12の全体、AT-15〜18 |
| P3 知識管理 | proposal / approval / memory / skill versions | AT-09〜10、AT-14の知識側 |
| P4 還流 | Codex/Claude用projection、初回セットアップ | AT-11、AT-13のE2E、AT-14の配布側 |
| P5 運用 | backup / restore / health / load tests | 再起動・並列・ドリフト・障害注入 |

### 10.3 最終E2Eシナリオ

1. herdrでCodexを直接起動し、誤った仮説をユーザーが訂正して問題を解決する。
2. Collectorをいったん停止した状態でログが追記され、その後再実行して取りこぼしを回収する。
3. マスキング・Triage後も単発の訂正と最終成功条件がdigestに残る。
4. Reviewerが根拠付きMemory/Skill候補を生成し、検証を通った候補が自動公開される。
5. その知識を関連プロジェクトの新規Claude Codeセッションで利用できる。
6. 別プロジェクトや検証前の候補には一切配布されず、ユーザーが無効化・削除でき、過去の版へ復元できる。
7. Hermesがインストールされていなくてもこの全過程が動作する。

---

## 11. 設計判断とトレーサビリティ

### 11.1 基本設計判断（BD）

| ID | 判断 | 理由 | 根拠 |
|---|---|---|---|
| BD-01 | ログ定期回収を必須、herdrイベントを最適化とする | イベント欠落/復旧に強い | DR-01、FR-03〜07 |
| BD-02 | 外部ログは一次資料、DBは正規化イベントと知識を保持 | 情報の出所と再処理性を保つ | DR-02、FR-09〜10 |
| BD-03 | CursorとEventを一括commitする | 欠落・二重反映の回避 | FR-03〜05、NFR-02 |
| BD-04 | Mask→Template→Triage→必要時LLM | トークン削減と情報再現を両立 | DR-08〜11、FR-39〜42 |
| BD-05 | Reviewerに書込み権限を与えない | 不信頼ログによる誤操作を抑止 | DR-03、NFR-04 |
| BD-06 | 【取り下げ 2026-11-21】初期は全知識の公開に人間承認（記録として残す）。自動公開と事後の訂正に置換 | 誤学習と範囲逸脱は封じ込めと事後の訂正で防ぐ | FR-23〜26、NFR-05 |
| BD-07 | 知識の正本は一つ、配布は派生物 | agent別の内容ずれを防ぐ | DR-04、FR-29〜33 |
| BD-08 | 初期は単一LLMジョブ・低優先度 | 開発セッションの負荷を守る | DR-07、FR-34〜38 |
| BD-09 | Curatorは差分・類似候補中心 | 全件LLMレビューを避ける | DR-05、FR-27〜28 |
| BD-10 | Hermesのコード・実行環境に依存しない | 独立ハーネスという確定方針 | NFR-01、要件§7 |
| BD-11 | 既存の指示ファイルは明示導入以外で編集しない | ユーザー管理のルールを守る | FR-30〜33 |
| BD-12 | project不明・共有不明は隔離する | プロジェクト境界を保護 | NFR-05、FR-20 |

### 11.2 将来課題に送るもの

- Hermes以上の高度な自己検証、スキルの利用効果の厳密な因果評価。
- LLMLingua型の推論圧縮モデル、Graphiti型知識グラフ、意味検索の高度化。
- 稼働中セッションへ学習結果を即時注入する仕組み。
- 管理役の自律的なタスク配分、herdrボード、Jira等の業務システム統合。
- 大規模分散処理やマルチユーザーアクセス制御。

### 11.3 未決事項（P0〜P4で決める）

| ID | 未決事項 | 推奨仮置き | 確定ゲート |
|---|---|---|---|
| OD-01 | Pi / Mac mini実行先 | 最初はPiで実測 | P0 |
| OD-02 | herdrのイベント名・発火タイミング・API version | schemaで実機確認 | P0 |
| OD-03 | Codex/ClaudeのJSONL形式と原ログ保持 | fixtureで固定 | P0 |
| OD-04 | LLM接続と費用上限 | provider adapterで抽象化 **決定済み（2026-11-24 オーナー）：サブスクリプション内の実行役（Pi・Codex・Claude Code・Apple FM） 従量課金なし 日次 200,000 トークンで停止** | P2 |
| OD-05 | KnowledgeのDB・ファイル表現 | 軽量なローカルストア＋版付きファイル | P3 |
| OD-06 | Codex/Claudeへの注入の標準経路 | セットアップ時に明示登録 | P4 |
| OD-07 | ログとDBの保持・バックアップ期間 | 元ログの管理主体と区別 | P0/P5 |
| OD-08 | 既存`~/src/`の配置 | 移動せず参照で連携 | P0 |

**要件§11（D-01〜08）との対応**：D-03とD-05はODに直接の行が無い。番号が同じOD-03・OD-05は別の論点であり、対応しない。

| 要件§11 | 論点（要件） | 基本設計§11.3 | 扱い |
|---|---|---|---|
| D-01 | ハーネス実行場所（Pi / Mac mini） | OD-01 | 同じ論点 |
| D-02 | herdrイベントの実際の対象・挙動 | OD-02 | 同じ論点 |
| D-03 | ログ収集権限・対象範囲 | 直接の行なし | §1.4（許可したプロジェクトとログのみ対象）と§10.1「読取権限とスコープ」（許可パス以外を読めないことをP0で検証）で扱う |
| D-04 | LLM呼出手段・料金枠 | OD-04 | 同じ論点 |
| D-05 | メモリの自動確定条件 | 直接の行なし | F-05（§4.5）の初期MVP設定に従い、検証済みMemory/Skillはglobalを含め自動公開する。人の事前承認は設けず、公開後の不採用は保持した利用除外状態と履歴で扱う |
| D-06 | スキル配布方法 | OD-06 | 同じ論点（配布・注入の方法） |
| D-07 | 生ログ保管期間とバックアップ | OD-07 | 同じ論点 |
| D-08 | 既存`~/src/`リポジトリの位置 | OD-08 | 同じ論点 |
| なし | （要件§11に該当なし） | OD-03 | 基本設計で追加した論点（Codex/ClaudeのJSONL形式と原ログ保持） |
| なし | （要件§11に該当なし） | OD-05 | 基本設計で追加した論点（KnowledgeのDB・ファイル表現） |

---

## 12. 参考資料・用語

### 12.1 入力資料

- `ai-companion-requirements-v1.3.md`（上位要求、FR-01〜42、AT-01〜18）
- `ai-companion-design-rationale-v1.3.md`（DR-01〜11）
- `会話記録.md`（2026-11-10〜18：構想の変遷と未決事項）

### 12.2 公開仕様・研究（設計時の確認資料）

- herdr Plugins: https://herdr.dev/tui/docs/plugins/
- herdr CLI: https://herdr.dev/tui/docs/cli-reference/
- herdr Socket API / `herdr api schema --json`: https://herdr.dev/tui/docs/socket-api/
- herdr Integrations（Codex/Claude Codeのsession identity等）: https://herdr.dev/tui/docs/integrations/
- Hermes Agent（**設計ロジックだけを参照**）: https://github.com/NousResearch/hermes-agent
- Hermes Background Review: https://github.com/NousResearch/hermes-agent/blob/main/agent/background_review.py
- Hermes Curator: https://github.com/NousResearch/hermes-agent/blob/main/agent/curator.py
- LLMLingua / Drain / Mem0 / Graphiti / 観測マスキング：上位要件§12の研究リンク参照。数値性能は自プロジェクトの保証としない。

### 12.3 用語

- **Source**：Codex/Claude Codeなどの永続ログファイルとその識別情報。
- **Watermark/Cursor**：正常に確定したログの読み取り位置。一般的な増分ETLの考え方でありHermes固有機能ではない。
- **Event**：ログや状態ヒントを共通形式へ正規化した観測。
- **Masking**：LLM入力・二次保存用の低情報量な出力を隠す処理。原ログの破壊ではない。
- **Triage**：背景レビューを行う候補の選別。スキップは即時の学習見送りであり履歴削除ではない。
- **Digest**：根拠を維持した短いレビュー用の入力資料。
- **Memory**：短く保持する再利用可能な事実・判断・環境知識。
- **Skill**：繰り返し利用できる手順を`SKILL.md`で表現したもの。
- **Projection**：知識正本から生成するCodex/Claude Code向け配布物。

---

**基本設計の最終成功条件**：ある開発セッションで得られた有用な経験が、ユーザーの直接指示であっても自動的に取り込まれ、情報損失と機密漏えいを抑えた候補として学習され、検証後に自動公開されて別の新規開発セッションへ届けられる。これを**Hermes非依存**で実現する。
