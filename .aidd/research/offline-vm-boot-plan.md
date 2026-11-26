# 専用 macOS VM の安全な起動経路

## 対象範囲

`scripts/offline_vm_boot.swift --boot <bundle>` は、専用 root 直下の canonical lowercase `install-<UUID>.bundle` だけを受け付ける。root までの home 内祖先と bundle は symlink 不可、現在の owner、owner-only mode を検査し、bundle 内ファイル名が install 成果物の固定集合と一致することを要求する。manifest、hardware model、machine identifier、auxiliary storage、64 GiB disk、正常完了 marker の形式・owner・mode・size を fail-closed で検証する。marker は installer 成功後に作られた install launcher の形式と一致し、manifest と両識別情報を長さ付きで結合した完全一致を要求する。

構成は保存済み hardware model / machine identifier / auxiliary storage と manifest の CPU・memory を復元し、bundle 内の既存 system.raw を唯一の writable disk として設定する。launcher が追加する NIC、directory share、socket、USB、serial、console、audio、graphics、keyboard、pointing device はすべて空。VM object 化後も runtime の NIC、directory share、socket、USB、console が空であることを起動直前に検査する。外部接続機能・共有・socket・入力導線を追加せず、console・graphics・keyboard・pointing/audio も空とする。Clipboard は個別 device として構成せず、共有/console/graphics/keyboard 経路も提供しない。bundle を複製・削除する API も実装しない。

`--self-test` は owner-only 一時領域内の合成 bundle と注入した lifecycle closure のみを扱い、実 VM を作成・起動せず、Foundation Models も呼ばない。`--boot` は start API を最大30秒待ち、start 完了時は画面操作なしで直ちに stop を要求し、stop API も最大30秒待って `state == stopped` を確認する。start timeout 時は VM が stop 可の場合だけ stop を試み、start request が未解決なので必ず unconfirmed 扱いする。stop 不能、stop failure、stop timeout、停止状態の未確認も fail-closed に失敗報告する。今回 `--boot` は実行していない。独立レビューが終わるまで起動は禁止。実ゲストの初回 setup 状態は未検証で自動検知しないため、setup 完了とは判定しない。

## 合成検証

- 正常な完了 marker と manifest / identities を含む synthetic bundle が受理される。
- marker 欠落、途中書込み相当、内容改変、余計な entry、symlink は拒否される。
- 検証前後の bundle entry と manifest は不変であり、複製・削除されない。
- synthetic config でも外部接続/共有/入出力デバイス設定が空であることを検証する。
- 注入した正常 start-stop、start timeout、stop failure、stop timeout が bounded / fail-closed になることを検証する。
- 実機上の VM init / start / stop、実 bundle の読み込み、guest setup、実ゲストの NIC 不在、OS service 通信は確認しない。

## Apple API 根拠と限界

インストール済み SDK の `VZMacPlatformConfiguration.h` は、VM 再ロード時に hardware model、machine identifier、auxiliary storage を元の値へ復元する要件を記載する。`VZMacHardwareModel.h` と `VZMacMachineIdentifier.h` は `dataRepresentation` と復元 initializer を定義する。`VZMacAuxiliaryStorage.h` は既存 auxiliary storage のロード API を示す。`VZVirtualMachine.h` は構成からの VM 作成と main queue 上での操作・callback 要件、start API、runtime device lists を示す。

NIC がない構成は guest に設定するネットワーク device が空であることだけを意味し、Virtualization.framework やホスト OS service を含む通信がない保証ではない。通常起動後に guest NIC が実際にないこと、OS service の通信境界、Foundation Models が使えることはいずれも未検証。guest setup/操作、model 利用・ダウンロード、データ入力、ログや DB 読取りは禁止し、今回行わない。

guest setup または起動中に管理者認証、Apple ID、利用規約同意、課金、ホスト設定変更が必要になった場合は自動実行せず停止する。Manager 経由でオーナーの判断を待ち、承認前に続行しない。実ゲストの setup 状態は自動検知されず、完了とも未完了とも判定しない。画面を扱えない現在の経路では start 完了検知後にただちに stop し、setup 操作へ進まない。

headless start/stop により guest が既存 bundle 内の `system.raw` と auxiliary storage を変更する可能性がある。launcher 自体は既存 bundle を削除・複製せず、専用 root 外へ guest 共有 path を提示しないが、framework/host 内部動作による I/O 全般を禁止・検証したものではない。同一 UID の並行改変・TOCTOU 競合も防止しない。
