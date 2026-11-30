# 第三者出典

**COS の会話木と view は OptChat と pi-optchat の設計を参考にする**

- OptChat（UniiChat）：Victor Taelin の [gist `3c190e06f34aba0c69f49042c526093269604935`](https://gist.github.com/VictorTaelin/91837951a5ce5b38f341ec1ba1df6449/3c190e06f34aba0c69f49042c526093269604935)
- pi-optchat：[コミット `c1c4cac95bf971577638e4dbd73797363bc5e815`](https://github.com/jonaslsaa/pi-optchat/tree/c1c4cac95bf971577638e4dbd73797363bc5e815)
- COS の方針：参考版から抽象仕様をまとめ コードとプロンプトは独自に実装する

## 権利条件

- pi-optchat の [LICENSE](https://github.com/jonaslsaa/pi-optchat/blob/c1c4cac95bf971577638e4dbd73797363bc5e815/LICENSE)：Jonas Silva の原作者による実装を MIT License で許諾 コピーまたは実質的な部分への著作権表示と許諾表示の同梱が条件
- pi-optchat の [THIRD_PARTY_NOTICES.md](https://github.com/jonaslsaa/pi-optchat/blob/c1c4cac95bf971577638e4dbd73797363bc5e815/THIRD_PARTY_NOTICES.md)：OptChat 原文は pi-optchat の MIT 許諾で再ライセンスされないと明記
- OptChat 原案：上記 gist の参照版について利用条件は未確認

## 確認範囲と限界

- 確認対象：上記参照版の gist・pi-optchat の LICENSE・通知・会話木とプロンプトに関連するコードおよび資料
- COS 側：`src/cos_memory/chat/view.py`・`candidate_view.py`・`src/cos_memory/conversation/tree.py`・関連する要約指示と会話木資料・`docs/orchestrator/memory-v2.md`
- 共通する設計：兄弟ノードをまとめる順序の計算は `src/cos_memory/chat/view.py` と pi-optchat の `src/core/memory.ts` および OptChat の §3.2 に対応 COS は独自の保存と要約処理を使う
- 確認した原文引用：`docs/orchestrator/memory-v2.md` §4.4 の規則に OptChat §5 の英文の一部を掲載していたため 日本語の要約に置換 既存の原典リンクは維持
- 類似を確認した案：同書 §7.2 の以前の日本語規則案は OptChat のプロンプトと構成・順序が近いため 機能要件に書き換え
- 未検証：全ファイル・全履歴の網羅的な照合と OptChat 原案の利用条件の判断
