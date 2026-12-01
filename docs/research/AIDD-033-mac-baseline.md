# AIDD-033：Mac 部分確認ベースライン

## 結論

AIDD-030・024 の global 適格性判定および実際の新規セッションへの配布経路は未実装のため、全経路の受入確認ではない。既存のテストで、合成ログの project 解決・取込と、DB 正本から一時配布物を生成して project 分離・訂正・無効化を反映する局所経路を確認した。性能閾値と合否値は未決なので設定しない。

## 実行条件・使用データ

- 実行日：2026-11-23
- OS：macOS 27.2.1（Build 26B131）
- Python：3.15.2
- CPU：14 論理 CPU（`sysctl -n hw.ncpu`）
- メモリ：51,539,607,552 bytes（`sysctl -n hw.memsize`）
- 作業領域のファイルシステム：926 GiB、実行時空き 803 GiB（`df -h .`）
- 対象：既存の unittest。合成 fixture、テスト専用一時ディレクトリと SQLite DB を使用し、実ログ・ユーザーデータ・本番領域は対象外。
- 性能値はテスト一括実行時の単発値であり、代表負荷・比較基準・性能保証ではない。

## 確認結果

- `tests.memory.test_session_project`：project を cwd から確定し、異なる project の cwd へ移動しても既存 session の所属を変えないこと、project 不一致を隔離し設定修正後に解決可能なことを確認。
- `tests.memory.test_distribute`：project 指定での決定論的生成、他 project/global/revoked/tombstone の除外、一時 projection からの読込、訂正版への置換と revoke 後の除外を確認。
- `tests.memory.test_ingest_idempotent`、`tests.memory.test_knowledge`、`tests.memory.test_review_jobs` も同時実行し合計 60 tests 成功。
- global は `distribute.generate` が配布先として拒否し、global knowledge を project 配布物から除外する保守側の境界まで確認。実運用の適格性検査・positive 判定はない。
- `run` コマンドの docstring では取込までで Provider を初期化しない。CLI 実行で外部通信の不存在をネットワーク監視したわけではなく、通信なしの実測証明は未実施。試験自体は外部サービスを設定せず fake/テストデータのみを使用。

## 実行コマンドと測定値

```sh
sw_vers
python3 --version
sysctl -n hw.ncpu hw.memsize
df -h .
/usr/bin/time -l env PYTHONPATH=src python3 -m unittest \
  tests.memory.test_session_project tests.memory.test_distribute tests.memory.test_ingest_idempotent \
  tests.memory.test_knowledge tests.memory.test_review_jobs
```

結果：60 tests、0.536 秒（unittest）、`time -l` の real 0.60 秒 / user 0.21 秒 / sys 0.17 秒、最大 RSS 41,697,280 bytes、peak memory footprint 27,558,368 bytes、page faults 1、swap 0、block input 0、block output 0。これらはコマンド全体の値で、CPU 使用率・アプリ単体の I/O バイト数・個別段階の時間は測定不能。

## 未検証・限界

- AIDD-030 global 判定器（positive、不確実隔離の実運用判定）と AIDD-024 の本番相当の生成・新規セッション読込は未実装／未確認。確認した読込はテスト内の一時投影。
- 収集から知識化・配布・訂正までを1つの実行可能 CLI 経路として連結した試験、実際の herdr、Pi、実セッションは未検証。
- CPU 使用率、実処理時の I/O 量、長時間・大規模データ負荷、反復測定、ネットワーク監視は未実施。性能合格値は未決。
- 外部通信なしの根拠は選択したテスト経路がローカル合成 fixture / 一時 SQLite のみであり、対象コード経路に実 Provider 呼出しを設定しなかったこと。OS レベルで通信を遮断・観測した証拠ではない。
