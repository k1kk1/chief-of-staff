# worker への spec の雛形

**入力はチケット・所有ファイル・役割だけ（防護柵1） タスク本文は worker 自身に読ませる**

```text
あなたは AIDD の <役割名> です
役割：<roles.md の役割の本文のパス> の本文に従う（frontmatter は無視）
チケット：tickets/aidd/AIDD-0xx.md を読む（他のチケットは読まない）
担当の段階：<実装 / 修正と簡易確認 / レビュー など>
変更してよいファイル：<所有ファイル> （reviewer は「なし」）
確認：<AGENTS.md の差分確認のコマンド>
コミット：<実装担当は「チケットごとに1コミット」 reviewer は「しない」>
台帳（tickets/aidd/README.md）とチケットの Status は変更しない（Manager が更新）
返却：worker_done の本文を `mktemp` で作ったファイルに書き `--body-file` で渡す（`--body` はバッククォートが消え 固定名のファイルは並列の worker と衝突するため使わない）
返却の形式：1行1項目で 結論: / 完了した段階: / ファイル:行: / 変更一覧: / コマンドと結果: / 未検証: / リスク: を30行以内（3文の要約にしない）
判断に迷う点は推測せず ask で Manager に聞く
```

reviewer の場合に加える行

```text
レビュー対象：git diff <基点>..HEAD（バッチの差分）と各チケットの受け入れ条件
指摘は ファイル:行 / 重要度（BLOCKER・MAJOR・MINOR）/ 理由 / 必要な修正 BLOCKER・MAJOR の件数を明記
```
