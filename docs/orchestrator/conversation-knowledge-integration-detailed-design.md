# COS オーケストレーターと会話木・知識DBの接続詳細設計

**管理役は入口から必要な参照を辿り 知識の現行版と作業状態を別々に確認する**

- 版：v0.1
- 状態：COS-004 の接続設計案  接続実装ではない
- 上位：`docs/orchestrator/conversation-knowledge-integration-requirements.md`・`docs/orchestrator/conversation-knowledge-integration-basic-design.md`
- 会話木の正本：`docs/memory/conversation-tree-requirements.md`・`docs/memory/conversation-tree-basic-design.md`・`docs/memory/conversation-tree-detailed-design.md` の CT-DD-07
- Workspace：`docs/orchestrator/workspace-context-contract.md`・`src/cos_orchestrator/task_workspace.py`
- 非対象：木の生成・検索・縮約アルゴリズムの再設計  知識DBの仕様変更  本番 DB の操作

## 対応表

**利用場面から CT-DD-07 の接点へ接続し 木の内部設計は参照先に委ねる**

| COS-002 の要件・利用場面 | COS-003 の経路 | CT-DD-07 の接点と補足 | 本書 |
| --- | --- | --- | --- |
| 起動時の入口と鮮度 | 管理役 ← 接続層 ← `index.md` | `ct index`・`ct status`・入口注入案  更新時刻と最終取込は別 | 入口 |
| 日常会話・段階的参照 | 入口 → view → 枝 → 葉 → 元の発言 | `ct view`・`ct search`・`ct expand`  詳細は CT-DD-04・05 | 会話と参照 |
| 知識の深掘り・出所 | 知識DB → 版・出所 → 葉または原記録 | `knowledge search`・`ct origin`・`ct expand`  出所の限界は CT-DD-05 | 知識と現在状態 |
| 現在の正しさ | 現行知識 → Workspace → セッション・リポジトリの実測 | `ct ask` の verify 案  Workspace 読取操作は未決 | 知識と現在状態 |
| 空・誤判定 | 一方の探索 → 反対側 | `ct ask`・両検索  振り分けの規則は CT-DD-06 の提案 | 状態と後退 |
| 欠落・古さ・参照切れ | 利用可能な側へ後退し 未確認を表示 | `ct status`・`ct expand`・終了コード  原発言の識別は CT-DD-05 | 状態と後退 |
| 返却・委任先の境界 | タスク参照 → Workspace の返却と根拠 → 実測 | 薄い接続層  作業セッションは木を読まない | 知識と現在状態 |
| 更新と唯一の書き手 | COS Memory が入口を生成  管理役が読む | `ct ingest`・`ct build`・`ct view --refresh`・`ct index --write`・`ct sync` | 実装状態 |
| CT-FR-08〜10 | 木の整合・記録範囲・費用 | `ct check`・`ct status`・`ct build`  詳細は CT-DD-03・04・08 | 実装状態 |

## 実装状態と操作の区分

**以下の CLI 案と擬似入出力は利用可能なコマンドの保証ではない**

| 区分 | 操作・状態 |
| --- | --- |
| 現作業ツリーの実装 | `knowledge list`・`knowledge add`・`knowledge revoke` の CLI 定義あり  `knowledge list` は公開中の一覧であり検索や現行版確認専用の操作ではない  旧 schema の DB では一覧の読取前にも移行し得る |
| 別 branch | AIDD-063 のモデルなし `ct ingest`・`ct expand` は実装済みとの引き継ぎ  main 未統合  本書では実行や引数互換性を未確認 |
| CT-DD-07 の設計案 | `ct build`・`view`・`search`・`ask`・`origin`・`index`・`sync`・`status`・`check`・`knowledge search` は未実装  以下の使用例は擬似操作 |
| Workspace の実装 | `task_workspace.py` は Python 関数として作成・再開・worktree 接続・起動記録・返却収集・照合結果記録を持つ  汎用の Workspace 読取 CLI や横断検索はない |
| 本番 | 入口注入・更新契機・実セッション一巡・実機接続は未検証 |

- `task/index.yaml` は JSON 構文の YAML 1.2 サブセット  `task/overview.md` は発見用の投影
- `task/launches/<session-id>.json` と `task/returns/<session-id>.json` は対応する起動と返却の記録  `*-verification.json` は管理役の照合結果
- `record_return` は `awaiting_verification` にする  `verify_return` は根拠と判定を別に記録する  いずれも汎用の読み取り操作ではない
- 現行 main の `knowledge list` を含む `_open_db(query_only=True)` 経由の読取も 旧 schema では読み取り前に移行し得る  現行 main のこの経路に移行前の控え作成は保証されない  CT-DD-01 の控え作成は将来設計であり 適用前に実装を検証する
- 本番 DB を変更しない条件では旧 schema の DB に対して `knowledge list` を含む DB 接続操作を呼ばず 知識側を確認不能と表示する  別の利用可能な参照先だけを確認する
- `ct sync` は書き込みと要約時のモデル呼出を含む案  自動実行や承認済みを前提にしない

## 入口

**管理役の常時入力は入口だけとする推奨案  注入手段は未決**

1. 接続層は設定された `$AI_COMPANION_HOME/conversation/index.md` の存在と内容を確認する案  設定値と実在は実行時に確認
2. 得られた入口の更新時刻・最終取込時刻・未要約件数を管理役へ渡す  欠ける項目は不明とする
3. view と原ログは問い合わせ時に必要な範囲だけ読む  作業セッションには木を配布しない
4. 更新は COS Memory の書き手が担当する  候補は `ct index --write` または `ct sync`  誰がいつ起動するかは未決

擬似表示

```text
入口: 利用可能  更新: 2026-01-02T10:00Z
最終取込: 2026-01-02T09:00Z  未要約: 1
鮮度: 最終取込以降の会話は未確認
```

- 入口なし：`入口なし  会話木の状態は未確認`  知識・Workspace を個別に確認  本番 DB 無変更が条件なら知識 CLI は呼ばず確認不能とする
- 更新時刻のみ：`最終取込不明  最新会話までの鮮度は未確認`
- 未設定・読取失敗：理由を分けて表示  入口の空とは扱わない

## 会話と参照

**識別子を保持し 元の発言の取得結果を要約と分ける**

以下は CT-DD-07 の操作案と合成データによる擬似入出力  実行例ではない

| 入力 | 操作案・受け渡し | 擬似出力・管理役の表示 |
| --- | --- | --- |
| 過去の依頼 `project=P1` | `ct view` または `ct search "依頼" --project P1` | `0:2 過去の依頼の要約`  探索結果と project を表示 |
| 枝 `0:2` | `ct expand --id 0 --size 2 --project P1` | `0:1 依頼`・`1:1 返却`  選んだ葉へ進む |
| 葉 `0:1` | `ct expand --id 0 --size 1 --project P1` | 元の発言と参照を表示  原文を確認できた場合だけ確認済みとする |
| 葉のタスク参照 `T1` | 既知の Workspace root と明示 task ID `T1` から候補を解決し `task/index.yaml` の task ID・project・repo を照合  一致した場合だけ `overview.md`・該当 `launches/`・`returns/` を読む案 | 候補が不明・欠落・不一致なら別タスクを推測せず参照を未確認と表示  返却の主張と照合記録を区別 |
| 葉の知識参照 `K1` 版 `1` | 知識 ID・当時の版・対象 project を知識側へ引き継ぐ | 当時の版と現行の版・状態を区別  現行を取得できなければ不明 |
| 葉のログ参照 | `source_id`・世代・範囲・識別情報を引き継ぎ原記録と照合する案 | 世代または識別情報が違う場合は不一致  同じログと断定しない |

- Hermes 発言の位置は CT-DD-02 の `source_key`・`session_id`・`message_uid`・`part`  CT-DD-05 は固定した本文ハッシュに合う版を選ぶ案
- `--project` の未判定枝は省かない  混在した枝は展開  知識DBの project 境界は別に維持
- 葉の1行が原文と同じ短文でも 参照先の取得失敗を原文確認済みにしない

## 知識と現在状態

**出所の接続と現行状態の確認は別の操作**

| 入力 | 読取・操作案 | 擬似結果と表示 |
| --- | --- | --- |
| 手順の問い合わせ `P1` | `knowledge search "手順" --project P1` | `K1 v2 published`  対象 project・知識 ID・版・状態を表示 |
| `K1` の当時の版 `1` | `ct origin K1 --version 1` → 葉 `0:1` → `ct expand --id 0 --size 1 --project P1` | 葉と元の発言を表示  会話木に参照がある場合に限る |
| 会話木に参照のない知識 | `ct origin K1 --version 1` の案で出所記録を確認 | `会話木の出所なし` と記録された digest・原ログ範囲を表示  原記録が取れない場合は未確認 |
| 会話由来でない知識 | 同じ出所確認 | 記録された出所を表示  葉の存在は仮定しない |
| 現在も正しいか | `ct ask "今も正しいか" --project P1 --knowledge K1` の案  現行版・状態と Workspace の対象記録を別に確認 | `当時 v1 / 現在 v2 published` と実測時点を併記  現行状態または実測が取れなければ該当部分は未確認 |

- `ct origin` と知識の現行版・状態を取得する具体的な実装は未完成  `knowledge list` の存在だけで取り消し済みや全版の確認を保証しない
- 現在の `learn` は Codex・Claude Code の digest を対象とし 管理役の会話から知識を作らない  葉への知識参照の識別も未決
- 原ログの世代・範囲・識別情報を照合し 出所の食い違いは自動解決しない
- Workspace root は設定された既知の場所を使い 明示 task ID で候補を解決する案  横断検索は未実装  ID が欠落・解決不能なら自動的に別のタスクを選ばない
- Workspace は解決した候補の `index.yaml` にある task ID・project ID・repo を葉の参照と照合し `launches/`・`returns/` の session ID も照合する  一致した場合だけ `overview.md` の時刻と照合結果を読む案
- 実測は対応するセッションの状態と対象リポジトリの状態をそれぞれ取得する案  実行手段と接続方式は未決  記録だけで現在の完了を断定しない
- Done when ごとに達成・未達・未確認と根拠を示す  判断が変わる矛盾は出所と時点を付けて止める

## 状態と後退

**空・失敗・古さ・参照切れを別の結果として扱う**

| 状態・入力 | 読取または操作案 | 管理役の表示と次の経路 |
| --- | --- | --- |
| 木で一致0件 | `ct search` の成功結果を確認 | `木 P1: 一致なし`  知識側を探索 |
| 知識で一致0件 | `knowledge search` の成功結果を確認 | `知識 P1: 一致なし`  木を探索 |
| 両側で一致0件 | 各側の成功結果を確認 | `木・知識とも指定範囲で一致なし` |
| 片側が利用不能 | 操作の未実装・未設定・失敗を確認 | `木: 確認不能 / 知識: 一致なし`  利用可能な側は探索  失敗側を空としない |
| 入口が古い・未要約 | `index.md` と `ct status` の案 | 更新・最終取込・未要約の取得可能な値を表示  未取得値は不明 |
| 原発言の行または入力 DB がない | `ct expand` の案 | `元の発言なし`  葉と参照があれば表示  原文未確認 |
| 発言の固定版が見つからない | 同上 | `元の発言が変わった`  葉と取得できた版を区別  同一視しない |
| ログ世代・識別情報の不一致 | ログ参照と現物を照合 | `ログの世代が変わった` または識別情報不一致  当時の原文は未確認 |
| 知識が取り消し済み・旧版 | 版と状態の取得案 | 当時の版と現在の取り消し・新版を区別  現行状態が得られない場合は未確認 |
| Workspace・セッション・repo の読取不能 | 各記録と実測の取得結果を別に確認 | 最終確認時点と確認不能な対象を表示  再開前に再照合 |
| タスク ID 欠落・Workspace 未解決・ID／project／repo 不一致 | 既知の root の候補と `index.yaml` の同一性を照合 | `タスク参照: 確認不能`  他のタスクの返却で代用せず完了判定を止める |

- CT-DD-07 の終了コード案は 0 が成功・結果なし・未生成残りを含む  1 はエラー  2 は入力・設定エラー  3 はロック  4 は上限による延期
- 終了コード 0 だけでは取込・要約・最新性の完了を意味しない  状態と件数を確認
- 再試行は不足した実装・設定・参照先の復旧後  更新や書き込みを自動実行しない

## 合成データによる確認手順

**以下は実装後に行う試験設計  今回の実行結果ではない**

前提

- 一時ディレクトリ内に合成入口・Hermes 風入力・知識・Workspace・リポジトリ・セッション応答を用意  実 DB・実モデル・実セッションを使わない
- 読取・接続の未実装部分は固定応答の Mock に置換  `ct` 操作と `knowledge search` は擬似操作  実 CLI の成功と混同しない
- データ：project `P1`  task `T1`  session `S1`  葉 `0:1` に原発言と知識 `K1` 版 `1` の参照  知識の現行版 `2` は公開中
- 出所の葉は試験用に固定データとして与える  実際の知識作成や参照付与の実装を前提にしない
- Workspace は `task/index.yaml` に `T1`・`P1`・repo を置き `overview.md`・`launches/S1.json`・`returns/S1.json`・照合結果を用意  repo とセッション状態は固定応答

1. 起動：入口に更新時刻・最終取込・未要約を用意  管理役への入力に入口だけが渡り view・原ログ全文が含まれないことを確認  入口なしと時刻欠落でも未確認が表示されることを確認
2. 会話木から原ログ：擬似 `ct view` の `0:2` → `ct expand` の `0:1` → 合成原発言を辿る  ID・project・原発言の一致を確認  発言欠落と本文変更を別の固定応答にして表示を確認
3. 知識から出所：擬似 `knowledge search` で `K1` を返し `ct origin K1 --version 1` から `0:1` と合成原発言へ辿る  葉の参照なしの場合は出所記録のみを表示することを確認
4. 現行版と作業状態：`K1 v1` と現行 `v2 published` を並べ Workspace の `T1`・`S1` と固定セッション・repo の実測結果を照合  各時点と Done when の判定を確認  一方の実測失敗時はその部分が未確認になることを確認
5. 空と失敗：木0件→知識あり  知識0件→木あり  両側0件  一方失敗の4条件を固定応答で試し 探した側と結果の表示を比較
6. 不一致：知識の取り消し・現行版不明・ログ世代変更に加え タスク ID 欠落・既知 root に候補なし・`index.yaml` の task ID／project／repo 不一致を別々に与える  別タスクを推測せず `タスク参照: 確認不能` と表示し完了判定を止めることを確認
7. DB 読取の境界：旧 schema の合成 DB を用意し 本番 DB 無変更が条件の場合は `knowledge list` を含む DB 接続を呼ばず 知識を確認不能と表示することを確認  将来の移行経路の控え作成は別の試験で確認する

- 合否：各段で入力 ID・版・project・参照先と表示が上記の期待に一致  未実装の操作は Mock の試験結果として記録
- 本番未検証：実際の Orca・Hermes・Pi への入口提供  実 DB・実モデル・実セッション・実機への適用  実運用の鮮度
- 残る決定：入口注入方式  更新契機  Workspace と実測の読取操作  知識 ID・版から葉への実際の接続
