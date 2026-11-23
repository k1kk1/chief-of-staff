# オフライン macOS 仮想マシンの実現性調査

確認日：2026-11-23（ホスト macOS 27.2.1 / Apple M4 Pro / 48 GiB）

## 結論

| 項目 | 判定 | 根拠・制約 |
| --- | --- | --- |
| Mac 上で無料の仮想化基盤を使う | 利用可能（基盤） | macOS 同梱の Apple Virtualization.framework と Swift がある。Apple は Apple silicon 上で macOS VM を作成・実行する公式サンプルを公開。追加の有料アプリは確認されなかった。 |
| 管理者認証なしで専用 VM を作成 | 未検証・要件あり | 専用 VM の作成・初回起動はしていない。Apple の `VZMacOSRestoreImage` 文書は restore image のロードに `com.apple.security.virtualization` entitlement が必要と明記する。今回の metadata 照会は entitlement 付きアドホック署名バイナリで成功したが、VM 実行の署名・entitlement 適用条件や管理者認証要否までは確認できず、「無料・管理者認証不要」と結論しない。 |
| Apple Foundation Models を macOS ゲストで利用 | 未検証 | Apple の公開資料はモデル利用可否を `SystemLanguageModel.availability` で判定するよう説明するが、Virtualization.framework の macOS ゲストで Foundation Models が提供されるとは明記していない。ホストの合成生成成功はゲストの可用性を示さない。 |
| OS サービスを含む外部ネットワーク遮断 | 構成上は可能、未実証 | Apple API では VM に公開するネットワークデバイスを `VZVirtualMachineConfiguration.networkDevices` で指定する。空の配列で構成すれば VM に仮想 NIC を公開しない設計にできる。ゲスト内にインターフェースがないことを起動後に確認し、オフライン状態で経路試験するまでは遮断を保証したとは扱わない。 |
| VM 準備と合成推論検証 | 未実施 | 安全な Apple restore image download 段階は `scripts/offline_vm_probe.swift --download` として実装済みだが、取得は未実行。VM の作成・インストール・起動は未実装。Foundation Models 対応も未検証。 |

## 信頼境界

- ホスト通常通信には変更を加えていない。ホストのファイアウォール、VPN、ルーティング、DNS、既存 VM 設定は操作していない。
- ゲストに NIC を付けない構成は、ゲスト OS の各サービスが外部へ送信するネットワーク経路を与えないための制御候補。これはゲスト設定・実機確認が必要であり、ホスト側の別経路やゲストからホストへの共有機能まで試験済みという意味ではない。
- モデル取得・OS インストールのネットワークが必要なら、ホスト上で Apple 公開配布物を取得してから VM を構成する段階を分離する。モデル準備の通信を許可したまま実データを VM に持ち込むことはしない。
- 今回は実会話、DB、秘密を読み込まず、VM にデータを転送していない。PCC も使用していない。

## 保存領域・容量

- 今回作成した VM / VM ディスク / IPSW：なし。リポジトリ外の専用ディレクトリも作成していない。2026-11-23 の追加調査で metadata 照会と HEAD は成功したが、サイズだけを取得しイメージ本体のダウンロードや VM 作成には進んでいない。
- Apple の公式サンプルは macOS restore image（`.ipsw`）をネットワークから取得し、VM bundle と VM images を作成する例を示す。必要となる具体的な IPSW 容量、インストール後ディスク容量、モデル用ストレージ容量は本調査で測定・確定していない。
- 既存ディスクや VM を上書き・削除していない。容量が不明なまま大きな取得・VM 作成を開始しなかった。

## 証拠・実施内容

- `sw_vers`：macOS 27.2.1（Build 26B131）。`sysctl -n hw.memsize`：51,539,607,552 bytes（48 GiB）。Apple Silicon arm64。
- `command -v swift`：`/usr/bin/swift`。`/Applications` に UTM / Parallels / VMware は見つからず、`tart`・`utmctl`・`qemu-system-aarch64` は見つからなかった。
- Apple Developer「[Running macOS in a virtual machine on Apple silicon](https://developer.apple.com/documentation/virtualization/running_macos_in_a_virtual_machine_on_apple_silicon)」および公式 JSON：restore image は `.ipsw`、公式例はネットワークから最新 restore image を取得し、VM bundle と VM images を作成する。macOS 27 の公式サンプル説明を確認。
- Apple Developer「[VZMacOSRestoreImage](https://developer.apple.com/documentation/virtualization/vzmacosrestoreimage)」：restore image の対象 OS・対応構成に関する API。同ページは restore image のロードに `com.apple.security.virtualization` entitlement が必要と明記。
- Apple Developer「[VZVirtualMachineConfiguration](https://developer.apple.com/documentation/virtualization/vzvirtualmachineconfiguration)」：VM に公開する network devices の配列を構成する API。
- Apple Developer「[SystemLanguageModel](https://developer.apple.com/documentation/foundationmodels/systemlanguagemodel)」：availability の `.unavailable(.deviceNotEligible)` / `.modelNotReady` などを例示。VM ゲスト対応保証の記述は確認できなかった。
- 確認コマンド：`sw_vers`、`sysctl -n hw.memsize`、`command -v ...`、`find /Applications ...`、Apple 公開ページ/JSON の HTTPS GET。OS image やモデルをダウンロードしていない。
- 2026-11-23 の追加確認：`scripts/offline_vm_probe.swift` を `xcrun swiftc -parse-as-library` でコンパイルし、所有者専用の一時ディレクトリ内に出力した自作バイナリだけへ `com.apple.security.virtualization=true` を付けてアドホック署名。署名・entitlement を確認後、`VZMacOSRestoreImage.latestSupported` が成功した。署名なしでは同じ照会が `VZErrorDomain Code=10001`（restore image catalog load failure）だったため entitlement が原因候補だが、単一差分の対照試験であり原因を確定したとはしない。API が返した URL は HTTPS `updates.cdn-apple.com`（Apple Virtualization API 由来）、HEAD 200、Content-Length `25,595,954,706` bytes（約23.84 GiB）、受信 body 0 bytes。restore image はダウンロードしていない。VM・専用ディレクトリは作成しておらず、既存の署名・設定・VMにも触れていない。
- 2026-11-24 の容量検査修正：`offline_vm_probe.swift --download` は API 由来 Apple HTTPS host のみ、HEAD 200 とサイズ上限（25,595,954,706 bytes）を検査し、実際の保存先として新規 owner-only 0700 ディレクトリを作成・検証後にそのローカル directory URL から空き容量を取得する。HEAD の remote URL から容量を問い合わせず、CLI は承認上限・HEAD 必要量・確認済み destination available bytes を出力する。UUID のみの出力先、O_EXCL/O_NOFOLLOW の 0600 部分ファイル、上書き拒否、redirect 拒否、Content-Length の照合、失敗時 artifact 保全を実装。`--self-test` は Apple URL allowlist、空の NIC・directory-sharing 設定、0700 dir、symlink 拒否、既存 dir/file の排他・内容保持を合成確認する。空の VM configuration は試験用に生成するだけで、インストーラや VM に接続・起動する機能はない。launcher はまだ実行しておらず、実イメージの取得・VM作成/インストール/起動は行っていない。VM install/bootstrap は未実装（ゲスト初期設定・規約・ログイン要否が未確認のため）。restore image の実取得前に独立レビューが必要。対象 Python test 2件と Swift compile / self-test は成功。
- 2026-11-24 の Apple公式API `VZMacOSRestoreImage.latestSupported` metadata-only 照会（試験バイナリだけ ad-hoc entitlement 署名）で返った URL の shape：HTTPS `updates.cdn-apple.com`、percent-encoded path `/2026FallFCS/{canonical-UUID}/UniversalMac_27.2.1_26B131_Restore.ipsw`、path 内に percent-encoding なし、3 path components。query・資格情報は記録していない。URL 自体への HEAD/GET はせず、IPSW も取得していない。launcher はこの観測済み `2026FallFCS` path 形状だけを許し、API が別形状を返せば拒否する。Apple API 文書：[VZMacOSRestoreImage.latestSupported](https://developer.apple.com/documentation/virtualization/vzmacosrestoreimage/latestsupported)。

## 未検証・次の条件

1. Apple Foundation Models が macOS 仮想ゲストで利用可能か（ゲストで公開 API を実行し、availability と合成生成で確認）。
2. VM 作成・macOS インストールに管理者認証が不要か、VM と展開後の OS に必要な保存容量。restore image のサイズは HEAD で確認済み。
3. ゲスト起動後に NIC が存在しないこと、ゲストから外部宛通信が失敗すること、および共有機能が意図せず通信経路を作らないこと。
4. 合成推論・失敗条件。VM を作成していないため試験結果なし。
5. VM install/bootstrap 実装と管理者認証・ゲスト初期設定/規約が不要かの確認。そこに進む前に独立レビューが必要。
6. 署名なし照会の `Code=10001` の原因確定（entitlement 付き照会では成功したが、因果は未確定）。
7. `com.apple.security.virtualization` entitlement を使った macOS VM の実行条件・署名要件。未確認の認証や権限変更が必要なら停止して確認する。
8. 公開 API が返した restore URL は Apple CDN domain と HTTPS を確認。ファイル本体をダウンロードしての署名・チェックサム検証は未実施。

上記は未確認のままなので、実会話・実 DB をゲストへ移す許可条件は成立していない。次段階では独立レビュー後に Apple の公式 restore image を取得し、ゲスト内 Foundation Models 対応を確認する。管理者認証や既存環境変更を求められた場合は停止して別途確認する。
