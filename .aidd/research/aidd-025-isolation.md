# AIDD-025 正解鍵隔離のローカル実行境界

評価対象プロセスは `tests/evaluation/isolation.py` の `run_isolated(argv)` で起動する。任意の非空argvを受け付けるが、macOS `/usr/bin/sandbox-exec` のOSポリシーの下で実行し、通常実行へのフォールバックはない。macOS以外、sandbox-exec不在、Gitディレクトリ不在、引数不正時は起動前に失敗する。`tests/evaluation/isolation_check.py` は同じ起動APIでローカルstubを実行する。

ポリシーは正解鍵ファイルの読み取り、リポジトリのGitデータ読み取り、全ネットワークを拒否する。stubは `run_input.json` を読み取り、鍵とGit設定の直接読取、鍵へのシンボリックリンク読取、鍵のハードリンク作成、localhost接続がOSに拒否されることを検証する。評価対象が非ゼロ終了した場合、呼出側は失敗として扱い、非隔離再試行をしない。

脅威モデルと限界：OSポリシーは、指定された正解鍵のパスを通じた読み取りと本リポジトリGitデータへのアクセスを隔離プロセスから拒否する。これはホスト全体を読み取り不可にするサンドボックスではなく、`allow default` のため対象プロセスはそれ以外のホストファイルを読め、ファイル作成もできる。評価対象を信頼できない任意コードとして扱う場合、別コピー・別経路に鍵が存在しないことを運用側で保証する必要があり、この実装は他の複製やホスト秘密まで保護すると主張しない。任意コマンドの子プロセスも同じsandbox制約を継承するが、システムの別の脆弱性やsandbox-exec自体の不具合は対象外。

検証コマンド：`python3 tests/evaluation/build_and_verify.py`、`python3 tests/evaluation/isolation_check.py`、`python3 -m unittest discover -s tests/evaluation -p 'test_isolation.py' -v`。現在のmacOS 27.2 / Python 3.15.2で入力読取成功、鍵/Git/リンク経由アクセス拒否、ネットワーク拒否、境界未提供時のフェイルクローズを確認した。外部通信・プロバイダ・インストールは不使用。`sandbox-exec` はmacOS固有かつ非推奨であり、別OS・別ホスト・将来のOS更新後は未検証。
