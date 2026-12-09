---
name: cos-rules-migration
description: COS の作業場所のルールを旧方式（AGENTS.md が製品ルールのコピー・個別ルールは AGENTS.cos.md）から新方式（AGENTS.md が個別ルール・製品ルールは ~/.cos 原本へのリンク）へ移行するスキル — 事前の控え・旧 AGENTS.md の判定・AGENTS.cos.md の引き継ぎ・安全境界の引き継ぎ・製品ルールのリンク化・事後確認 「COS のルールを新方式に移行して」「AGENTS.cos.md が残っている」「cos status に製品ルールのコピーが出る」などで使用
---

# COS ルール移行（旧方式 → 新方式）

エージェントが上から順に実行する手順。判断が要る箇所は **止めて利用者に確認** と書いてある。推測で進めない。

## 0. 前提と用語

| 用語 | 中身 |
| --- | --- |
| `COS_HOME` | 内部設定・DB・製品ルールの原本。既定 `~/.cos` |
| `COS_WORKSPACE` | 人間向けの作業場所。既定 `~/COS` |
| 作業場所 | 全体用 `$COS_WORKSPACE/` と、登録済みの各プロジェクト `$COS_WORKSPACE/projects/<slug>/`（`project.md` がある directory） |
| 製品ルール | `AGENTS.global.md`（全体用）、`AGENTS.project.md`・`AGENTS.common.md`（プロジェクト用）。編集不可 |
| 個別ルール | 各作業場所の `AGENTS.md`。利用者が編集する |

| | 旧方式 | 新方式 |
| --- | --- | --- |
| 作業場所の `AGENTS.md` | 製品ルールの **コピー** | 個別ルール（利用者のもの） |
| 個別ルール | `AGENTS.cos.md` | `AGENTS.md` |
| 製品ルール | `AGENTS.md` にコピー | `$COS_HOME/AGENTS.<scope>.md` への **シンボリックリンク**（同名） |

**製品ルールは絶対にコピーしない。** 作業場所に置くのはリンクだけ。`cp`・`cp -L`・`rsync -L`・`rsync --copy-links`・`install`・Finder の複製・エディタでの「別名で保存」など、リンクを実ファイルにする手段を製品ルールに使わない。製品ルールの実ファイルは `$COS_HOME` の原本だけで、原本は `cos start` が配置する。

最初に変数を確定する。

```sh
COS_HOME="${COS_HOME:-$HOME/.cos}"
COS_WORKSPACE="${COS_WORKSPACE:-$HOME/COS}"
echo "$COS_HOME $COS_WORKSPACE"
ls -la "$COS_HOME"/AGENTS.*.md "$COS_WORKSPACE"/AGENTS*.md "$COS_WORKSPACE"/projects/*/AGENTS*.md 2>&1
```

- 起動中の COS オーケストレーター（`cos status` の「稼働中」）があれば、移行中にルールが変わることを利用者に伝え、止めるかどうか確認する。
- 旧 `AGENTS.cos.md` が 1 つも無く、`cos status` の「足りないもの」が製品ルールのコピー・リンク切れだけなら、§1 の控えの後 §5 だけ行えばよい。

## 1. 事前の控え

全体と各プロジェクトの `AGENTS*.md` を日付つきの directory へ控える。控えはリンクではなく中身が要るので、ここだけは実体をコピーしてよい（作業場所へは戻さない）。

```sh
BACKUP="$COS_HOME/backups/rules-migration-$(date +%Y%m%d)"
mkdir -p "$BACKUP/global"
cp -p "$COS_WORKSPACE"/AGENTS*.md "$BACKUP/global/" 2>/dev/null || true
for dir in "$COS_WORKSPACE"/projects/*/; do
  slug=$(basename "$dir")
  [ -f "$dir/project.md" ] || continue
  mkdir -p "$BACKUP/projects/$slug"
  cp -p "$dir"/AGENTS*.md "$BACKUP/projects/$slug/" 2>/dev/null || true
done
find "$BACKUP" -type f | sort
```

同じ日付の directory が既にあれば上書きせず、`-2` などを付けた別の名前にする。控えの一覧を利用者に報告する。

## 2. 旧 `AGENTS.md` が旧製品ルールのコピーかを判定する

作業場所ごとに `AGENTS.md`（シンボリックリンクなら触らず、§3 も飛ばして報告する）を調べる。次のどちらかなら「旧製品ルールのコピー（未編集）」と判定する。

1. **旧テンプレートと一致**：最後の旧方式の版（chief-of-staff リポジトリ `2a393a4`）の md5 は全体用 `b74c310504897fc9ef8a3439cdb00436`、プロジェクト用 `4ecb0a88a4184a838e7aa97858a265a0`。それ以前の版と照合するときは chief-of-staff リポジトリで次を実行する。

   ```sh
   for f in src/cos_orchestrator/home/AGENTS.global.md src/cos_orchestrator/home/AGENTS.project.md; do
     for c in $(git log --format=%h -- "$f"); do echo "$(git show "$c:$f" | md5) $c $f"; done
   done
   md5 "$COS_WORKSPACE/AGENTS.md" "$COS_WORKSPACE"/projects/*/AGENTS.md   # Linux は md5sum
   ```

2. **旧製品ルールの文面のまま**：1 行目が `# COS オーケストレーター — 全体用` または `# COS オーケストレーター — プロジェクト用` で、本文に「本ファイルは編集不可の製品ルール」がある。そのうえで旧テンプレートとの差分（`diff`）が無いこと、または差分が空行・行末だけであることを確認する。

どちらにも当たらない（利用者が書き足した・書き換えた・別の内容）なら **止めて利用者に確認** する。差分を見せ、残したい内容を個別ルールへ移すかどうかを決めてもらう。

`AGENTS.md` が既に新方式の個別ルール（1 行目が `# COS オーケストレーター — 個別ルール（編集可）` など、製品ルールの文面でない）なら、その作業場所は移行済みとして §3 を飛ばす。

## 3. 個別ルールを `AGENTS.md` へ移す

### 3.1 旧 `AGENTS.cos.md` がある作業場所

新しい `AGENTS.md` を次の順で組み立て、§2 で旧製品ルールのコピーと判定した `AGENTS.md` を置き換える（控えは §1 にある）。

1. 見出し `# COS オーケストレーター — 個別ルール（編集可）`
2. 製品ルールへの参照行
   - 全体用：`- COS固有の製品ルールは \`./AGENTS.global.md\` に従う（編集不可）。`
   - プロジェクト用：`- COS固有の製品ルールは \`./AGENTS.project.md\` と共通の \`../../AGENTS.global.md\` に従う（編集不可）。`
3. 旧 `AGENTS.cos.md` の本文（見出しと、旧製品ルールを説明する冒頭の段落を除いた部分）

本文中の参照は読みながら書き換える（機械的な一括置換はしない。意味を確かめて直す）。

| 旧 | 新 |
| --- | --- |
| 「製品ルール `AGENTS.md`」 | 全体用は `AGENTS.global.md`、プロジェクト用は `AGENTS.project.md`（共通は `AGENTS.common.md`） |
| `./AGENTS.cos.md`・`AGENTS.cos.md` | `./AGENTS.md` |
| `../../AGENTS.cos.md`（共通の個別ルール） | `../../AGENTS.md` |
| `<project_root>/AGENTS.cos.md` | そのまま残すかを利用者に確認（対象リポジトリのファイルは移行しない） |

書き終えたら `grep -n "AGENTS.cos" <作業場所>/AGENTS.md` が何も出さないことを確かめ、旧 `AGENTS.cos.md` を削除する。

### 3.2 旧 `AGENTS.cos.md` が無い作業場所

§2 で旧製品ルールのコピーと判定した `AGENTS.md` を削除する。新しい個別ルールの雛形は §5 の `cos start` が置く（`cos start` を使わない場合は 3.1 の見出しと参照行だけのファイルを作る）。

### 3.3 安全境界の引き継ぎ

旧製品ルールにあった次の安全境界は、新しい製品ルールから外れた。全体用 `$COS_WORKSPACE/AGENTS.md` に「安全境界（旧製品ルールから引き継ぎ）」節として加えるか、 **利用者に確認** して決める（黙って捨てない・黙って足さない）。

- 個別ルールの優先順は「作業場所の固有 > リポジトリの固有 > 共通」。安全境界や対象プロジェクトのルールと競合したら止めて確認する。
- 対象プロジェクトの作業・調査・委任時は、その `AGENTS.md`・`CLAUDE.md` を確認して尊重し、無断で書き換えない。
- COS Memory の実際の範囲と MCP の利用可否は起動結果で確認し、取得できない記憶から現在を断定しない。
- 公開済み知識の取り消しはオーナー指示があるときのみ行う。
- プロジェクト固有スキルは登録 project root 基準で参照し、共有へコピーしない。
- 既存の変更を保護し、同じファイルの同時編集を避ける。破壊的操作・外部公開・課金・データ消去などの不可逆な操作は利用者の事前承認を得る。

## 4. 移行しないもの

- 対象プロジェクトのリポジトリ（`<project_root>/AGENTS.md`・`CLAUDE.md`・`AGENTS.cos.md`）は変更しない。
- `$COS_HOME` に `AGENTS.md`・`AGENTS.cos.md`・プロジェクトフォルダを置かない（あれば利用者に確認してから整理する）。
- `config.toml`・`memory.toml`・`project.md`・DB は変更しない。

## 5. 製品ルールをリンクで置く

次のどちらかで行う。**コピーはしない。**

### A. `cos start`（推奨）

利用者に、どれか 1 つの作業場所で `cos start`（`cos start --global` でも `cos start --project <slug>` でもよい）を 1 回実行し、起動したエージェントをそのまま終了してもらう。`cos start` は

- パッケージ内の製品ルールを `$COS_HOME` の原本として配置し（差分があれば更新）、
- 起動した範囲に関係なく、全体用と登録済み全プロジェクトの製品ルールを原本へのリンクに張り直す（原本と同じ内容のコピー・リンク切れ・別の場所を指すリンクは置き換え、原本と内容の異なる実ファイルは空いている `AGENTS.<scope>.md.bak`（既にあれば `.bak.2` 以降）に控えてから置き換え、`$COS_WORKSPACE/projects` 配下の実ディレクトリでない作業場所には書かない）、
- 起動した範囲の個別ルール `AGENTS.md` が無ければ雛形を置く（既存の内容は上書きしない）。

エージェントの中から `cos start` を入れ子で起動しない。利用者に頼む。

### B. 手でリンクを張る

`$COS_HOME/AGENTS.global.md`・`AGENTS.project.md`・`AGENTS.common.md` が実ファイルで既にある場合だけ使う（無ければ A にする。原本を作業場所からコピーして作らない）。

```sh
for name in AGENTS.global.md AGENTS.project.md AGENTS.common.md; do
  [ -f "$COS_HOME/$name" ] && [ ! -L "$COS_HOME/$name" ] || { echo "原本 $COS_HOME/$name が無い: cos start を使う"; exit 1; }
done
backup() {  # backup <ファイル>: 空いている <ファイル>.bak（.bak.2 …）を排他的に作り、中身を写して一致を確かめる
  n=1; bak="$1.bak"
  until (set -C; : > "$bak") 2>/dev/null; do   # 既存の .bak やリンクは上書きせず次の名前へ
    n=$((n + 1)); bak="$1.bak.$n"
    [ "$n" -le 100 ] || { echo "控えの名前が空いていない: $1"; return 1; }
  done
  cat "$1" > "$bak" && cmp -s "$1" "$bak" || { echo "控えに失敗: $1 → $bak"; return 1; }
  echo "控えた: $1 → $bak"
}
link() {  # link <作業場所> <名前>
  dir="$1"; target="$1/$2"
  [ -L "$dir" ] && { echo "作業場所がシンボリックリンク: $dir（張らずに止める）"; return 1; }
  [ -d "$target" ] && [ ! -L "$target" ] && { echo "ファイルでもリンクでもない: $target"; return 1; }
  if [ -f "$target" ] && [ ! -L "$target" ] && ! cmp -s "$target" "$COS_HOME/$2"; then
    backup "$target" || return 1   # 控えが確かに取れたときだけ次の ln へ進む
  fi
  ln -sfn "$COS_HOME/$2" "$target"
}
link "$COS_WORKSPACE" AGENTS.global.md || exit 1
for dir in "$COS_WORKSPACE"/projects/*/; do
  dir="${dir%/}"
  [ -f "$dir/project.md" ] || continue
  link "$dir" AGENTS.project.md || exit 1
  link "$dir" AGENTS.common.md || exit 1
done
```

- 原本と内容の違う実ファイルは、空いている名前（`.bak`、既にあれば `.bak.2` 以降）へ控え、中身の一致を確かめてからリンクにする。控えに失敗したら、その場で止まりリンクは張らない。
- 作業場所がシンボリックリンク（`$COS_WORKSPACE/projects` の外を指す等）なら止まる。そこへは書かず、利用者に確認する。
- 途中で止まったら、表示されたメッセージと場所を利用者に報告し、確認してから再実行する（再実行しても張り済みのリンクと既存の控えは変わらない）。

## 6. 事後確認

すべて満たすまで完了と報告しない。

1. `cos status` の「足りないもの」に製品ルール・個別ルールの項目が無い（他の項目があれば内容をそのまま報告する）。
2. 全作業場所の製品ルールが原本を指している。

   ```sh
   ls -l "$COS_WORKSPACE"/AGENTS.global.md "$COS_WORKSPACE"/projects/*/AGENTS.project.md "$COS_WORKSPACE"/projects/*/AGENTS.common.md
   ```

   どれも `-> $COS_HOME/AGENTS.<scope>.md`（絶対パス）で、行頭が `l`。`-rw-` で始まる行（実ファイル）が 1 つも無い。
3. 旧 `AGENTS.cos.md` が残っていない：`ls "$COS_WORKSPACE"/AGENTS.cos.md "$COS_WORKSPACE"/projects/*/AGENTS.cos.md` が何も見つけない。
4. 各 `AGENTS.md` が個別ルールで、製品ルールへの参照行があり、`AGENTS.cos` の文字列を含まない。
5. `.bak` ができた作業場所があれば、その場所と内容の要約を報告し、利用者に要否を確認する（勝手に消さない）。

報告には、控えの場所・作業場所ごとの判定（§2）・移した内容・引き継いだ安全境界（§3.3）・§6 の結果を含める。

## 7. 別の Mac へ移すとき

`~/COS` を `cp -L`・`rsync -L`・クラウド同期・アーカイブ展開などで別の Mac へ移すと、製品ルールのリンクが実ファイルのコピーになることがある。移した後は `cos status` を実行し、「リンクでなく実ファイル」と出たら §5 を行う。
