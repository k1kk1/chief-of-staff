# AIDD-025 正解鍵隔離のローカル検証

評価対象の起動は `PYTHONPATH=src python3 tests/evaluation/isolation_check.py` を使う。この検証は macOS の `/usr/bin/sandbox-exec` を必須とし、起動に失敗した場合は非隔離で代替実行しない。サンドボックスポリシーは正解鍵の読み取り、`.git` 以下の読み取り、全ネットワークアクセスを拒否し、ペルソナ入力 `run_input.json` の読み取りだけを確認するローカルstubを実行する。

`python3 tests/evaluation/build_and_verify.py` は決定的入力生成・鍵ハッシュ検査を行うが、それ自体は隔離実行ではない。評価対象の実行を将来追加する場合も、対象プロセスを `sandbox-exec` のポリシー内で起動し、通常実行へのフォールバックを禁止すること。

検証例（macOS 27.2, Python 3.15.2）：生成検証成功、stubは入力を読み、OSポリシーによる鍵読み取り拒否を確認、ネットワーク拒否ポリシーで終了。外部プロバイダ・通信は使用していない。`sandbox-exec` はmacOS固有かつ非推奨のAPIであり、他OSでは未実装。OS更新後や別ホストでの有効性は未検証のため、実行前に同じ否定テストを再実施する。
