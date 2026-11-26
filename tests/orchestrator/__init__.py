"""テストパッケージ。

`python3 -m unittest tests.<module>`（パッケージとして import）でも `unittest discover -s tests`（tests を起点に import）でも
各試験が `import helpers` できるよう このディレクトリを sys.path の先頭へ足す。
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
