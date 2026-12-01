# Mac private Triage 実行記録

## 最新の結果

- Triage：成功。元DB・SQLite sidecarの実行前後fingerprintはSAME。
- 新DB集計：digest 3件、job 3件。project digest/job各3件、global digest/job各0件。
- 知識候補生成：未実施。judge jobを知識として扱っていない。

## 初回の結果

- 実行：失敗として中断。固定sandboxランチャーは成功を返さず、生成物を成功扱いしていない。
- 元DB：実行前後のファイル内容とSQLite sidecarの指紋が一致した。
- 集計：Triage完了を確認できないため、digest・judge job・project/global別件数は未取得。
- 知識候補生成：未実施。
- 安全措置：子プロセスのstdout/stderrは抑止。出力は隔離領域に留め、調査・再実行・消去は行っていない。

## 初回失敗時の制約

sandbox失敗のため処理を中断した。隔離領域内にDBファイルが存在するが、失敗結果を成功と誤認しないため読み取り・集計していない。隔離領域は所有者確認後に別途扱う。

## 合成DBによる原因調査

- 実DBには触れず、同じスキーマ・config構造・絶対パス形状の合成DBで起動失敗を再現した。
- 固定sandbox内の合成診断では、出力DBへのSQLite backup時に `sqlite3.OperationalError: unable to open database file` が発生した。stdout/stderrの診断は合成データだけに限定した。
- 合成実験でsandboxの書込み許可を専用出力親ディレクトリのsubpathに拡張すると処理が成功し、親ディレクトリ自身へのliteral書込み許可では失敗した。原因は出力DBのSQLite書込みに対する現在の許可範囲不足と判断した。
- 最小修正案：configを出力領域の外へ置き、空の所有者専用0700作業領域を専用出力親にして、その親のsubpath書込み許可を付与する。実DB再実行前に、同じ配置の合成試験と許可範囲の確認を行うこと。
- この修正案の範囲確認は未検証。実DB再実行・残存出力DBの確認や削除は行っていない。

## 再試行結果

- 固定sandbox再試行：失敗として中断。詳細出力は記録していない。
- 元DB・SQLite sidecar fingerprint=SAME。部分出力は保全し、読み取り・削除していない。
- Triage集計：未取得。知識候補生成：未実施。

## 固定stage修正後の再試行

- Triage：失敗として中断。固定stage=TIMEOUT。詳細診断は記録していない。
- 元DB・SQLite sidecar：実行前後fingerprint一致=SAME。部分出力は保全し、読取・削除していない。
- 件数：未取得。知識候補生成：未実施。

## Heartbeat・process group修正後の再試行

- Triage：失敗として停止。固定最後stage=BACKUP。例外詳細は記録していない。
- 元DB・SQLite sidecar fingerprint=SAME。部分成果は保全し、再試行・読取・削除をしていない。


## Backup deadline/status対応後の再試行

- Triage：失敗として中断。固定stage=BACKUP、backup status=OTHER。
- 元DB・SQLite sidecar fingerprint=SAME。部分出力は保持し、再試行・読取・削除をしていない。


## Backup status・page bucket診断後の再試行

- Triage：失敗として中断。固定stage=BACKUP、status=PROGRESS、progress=REPEATED、first remaining/total=SMALL/MEDIUM、last remaining/total=SMALL/MEDIUM。
- 元DB・SQLite sidecar fingerprint=SAME。部分出力は保持し、再試行・読取・削除をしていない。


## WAL snapshot固定後の再試行

- Triage：成功。固定network deny sandbox、provider none、global scopeなし。
- 元DB・SQLite sidecar fingerprint=SAME。新規作業領域mode 0700確認=YES。
- 新DB集計：digest=3、review job=3。project digest=3 / job=3、global digest=0 / job=0。
- 知識候補生成：未実施。judge jobを知識として扱っていない。
