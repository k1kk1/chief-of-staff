# 専用 macOS VM のオフラインインストール経路

## 実装範囲

`scripts/offline_vm_install.swift --install <path>` は、先行取得 launcher が作成した `~/Library/Application Support/ChiefOfStaff/OfflineVM/<canonical-lowercase-UUID>/restore.ipsw` だけを入力として受け付ける。専用 root までの固定 home 以下の全祖先を `lstat` で検査し、symlink でない owner 所有 directory で group/other 書込み不可、専用 root と取得 workspace は owner-only 0700 であることを確認する。入力は直下の canonical UUID directory 内の非 symlink 通常ファイル、現在の owner、0600、固定取得サイズを確認し、`VZMacOSRestoreImage.image(from:)` で Apple 公開 API にロードして host 対応性と macOS 構成要件を確認する。成功時に使える容量を 64 GiB disk + 2 GiB 余裕以上と fail-closed 判定し、新しい UUID bundle だけを作成する。これは bundle/installer 予約量の十分性を保証しない。失敗しても bundle・ディスク・入力を削除しない。

新規 `VZMacMachineIdentifier` を生成し、restore image の hardware model と同じ bundle に O_EXCL/0600 で `hardware-model.dat`・`machine-identifier.dat` として保存する。CPU・memory・diskBytes を記録する `manifest.txt` は install 前に作成後不変とし、installer 成功後のみ `INSTALL_COMPLETE` を O_EXCL/0600 で作る。マーカーは固定 header と長さ付きの不変 manifest・hardware model・machine identifier の全バイトを格納するため、これらの値変更もマーカー不一致となる。後続 launcher は bundle と manifest の形式、必須ディスク/識別情報ファイルの owner・mode・size、完了マーカーの完全一致を fail-closed で検証し、すべて成立したときだけ installed と扱う。マーカー欠落・内容改変・途中書込、manifest不正、必須ファイル欠落は installed と扱わない。install失敗/中断 bundle は保持し、再利用や自動削除をせず人手確認へ回す。後続 launcher 自体は本段階では未実装。VM configuration の作成・VM init・installer init/install は `@MainActor` に拘束し、VM/installer 生成前に main queue を precondition する。`VZMacOSInstaller` に渡す直前、同一の構成から NIC、directory sharing、socket、USB controller が空であることと API 構成検証を fail-closed で確認する。VM 起動 API、通常ゲスト起動コマンド、入力移送機能は実装していない。実行は独立レビュー完了まで禁止。

## Apple API 根拠

インストール済み SDK の `Virtualization.framework/Headers/VZMacOSRestoreImage.h` はローカル IPSW のロード API と restore image が記述する対応構成を示す。`VZMacOSInstaller.h` はインストーラにローカル file URL を渡すこと、VM 構成に macOS boot loader/platform を設定し、インストール開始 API を使う例を記載する。`VZMacOSConfigurationRequirements.h` と `VZMacPlatformConfiguration.h` は restore image の hardware model、CPU、メモリ要件と platform 設定を示す。Apple 公開資料：[Running macOS in a virtual machine on Apple silicon](https://developer.apple.com/documentation/virtualization/running_macos_in_a_virtual_machine_on_apple_silicon)、[VZMacOSRestoreImage](https://developer.apple.com/documentation/virtualization/vzmacosrestoreimage)、[VZMacOSInstaller](https://developer.apple.com/documentation/virtualization/vzmacosinstaller)。

容量上限64 GiBの system disk は実装上の保守的な固定値であり、Apple が要求する最小値・インストール後の実容量として確認したものではない。取得済み restore image が約25.6 GBであるため、そのサイズ・disk 上限・2 GiBの余裕を加えた空き容量を要求する。これらは実際のインストール成功を保証しない。

## 安全・未確認

- `--self-test` は固定合成データだけで canonical input 受入れ、nested/非canonical UUID/symlink/サイズ不一致の拒否、元ファイル保持、VM の外部接続デバイスなしを確認する。完了 marker の未作成（失敗相当）・途中内容・成功内容・marker改変を試し、成功marker作成前後で manifest の CPU/memory/disk 内容が不変であること、識別情報改変で completed 判定が拒否されることを確認する。合成試験は VM を作成・起動・インストールしない。同一 UID の並行プロセスによる TOCTOU 競合変更を防止せず、API load/サイズ検査も Apple の配布物署名検証を保証しない。独立した署名検証は未実施。
- 実 IPSW の読み取り、取得、インストール、VM 起動はこの作業中に行わない。許可は独立レビュー後に別途判断する。
- Foundation Models のゲスト対応、完全な無通信性、インストール成功、ゲストを使えることは未確認。空 NIC 構成はゲストのネットワークデバイスを省く設定であり、ホスト OS サービス等を含む通信境界を実証しない。Apple インストーラのネットワーク要否も未実行のため未確定。ネットワークが必要と判明した場合は NIC を足さず停止して報告する。
- 管理者認証、利用規約、Apple ID、課金、ホスト設定変更は自動実行しない。必要になった時点で Manager に報告する。
- SDK に restore image の load/installer/構成 API が存在することを確認。ツールチェーンは Command Line Tools のみで `xcodebuild` は利用できず、実行環境の entitlement/署名条件は未検証。
