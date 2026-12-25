"""书的升级步：每一步把 book.db 的结构从上一版改到下一版，只在版本落后的书第一次打开时跑一次。怎么跑（备份、事务、检查）在 db.py。

写一步的规矩。拿到的是关了外键、已经在事务里的 sqlite3 连接：
- 只用 conn.execute 手写 SQL，不引用模型类：模型以后还会变，写好的升级步要一直跑得出当年的结果。
- 不提交、不回滚，不用 executescript（它会先提交）：整次升级是一个事务，出错才能整个退回。写了会被拦下报错。
- 搬数据（INSERT … SELECT）两边都写明列名，不写 SELECT *：一版版升上来的书，列的先后和新库不一样。
- 建出来的表要和模型建的一致：新库不跑升级步，直接按模型建。
- 动了会记改动的表就清空 change_log 和 changes：里面存的是整行，列对不上就还原不了。
"""

import sqlite3
from collections.abc import Callable

# STEPS[n] 从 db.BASE_VERSION + n 升到下一版；每加一条，新库的版本号随之变化，不需要别的登记
STEPS: list[Callable[[sqlite3.Connection], None]] = []
