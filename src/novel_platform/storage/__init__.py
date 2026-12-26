"""所有文件访问都在这个包里：别的模块不接触文件路径，调用方 `from novel_platform.storage import cardstore, entries, ...`
再用 `cardstore.read_card(...)` 这样的写法。一本小说一个目录：

  book.db         SQLite：书（书名、创建时间、力量体系）、卷（含卷纲）、故事卡（含卡纲）、章的记录，
                  设定、人物，作者标记，看过的章，
                  每次改动（谁改的、改了哪些格子，撤销靠它）
  chapters/       章的正文，每章一个 <章id>.md，第一行是 "# 标题"
  会话/            聊天记录，一个对话一个 <对话id>.jsonl（不是作品内容）
  用量.jsonl       追加型的记录

子模块各管一件事：
  files    读写文本、jsonl、全局文件锁
  db       每本书一个 SQLite 库的引擎与会话；models 是它的表
  novels   小说目录和书对象的增删改查、库会话
  ids      全书所有对象共用的 id 空间
  kinds、entries、characters  设定：种类、条目和小规则、人物和他的各项（新建）
  abilities  力量体系：整份存取、一套一套改、AI 提的等点头
  setting_fields、setting_edit、setting_changes、setting_history  它们有哪些格子；改、收下、拒绝；跟着章的变化；变化记录
  setting_view、setting_text  按谁看、看哪个时候读设定；写成给模型看的文字
  shelf    卷和故事卡的排列：建、删、挪、升格、撤销升格（只有它改先后）
  timeline 故事的先后和全书第几章（现算）；章被删时，挂在上面的事接到前一章后面
  volumestore、cardstore、chapterstore  卷、故事卡、章各自的格子；章的正文文件在 chapterstore
  volumes  卷纲的十一格和读者盼着的大事
  route    剧情路线图：阶段、步、每步的变化、步对应哪几章；手里有什么、哪几步受影响由它算。
           route_graph 读和算、route_order 先后、route_cells 格子，只给它用
  issues   查出来的问题和作者怎么处理的
  reworks  照作者意见改好、等他定要不要的正文
  mdsections  卡、卷、章的文字怎么读怎么改、怎么称呼（纯函数）
  checks   几种对象共用的格子校验
  refs     内容引用（ref）的解析，按种类读、写
  marks    作者标记表的存取（在调用方的事务里）
  authors  每段文字是谁写的
  changes  一次改动：开、续记、撤、恢复、列出来；改全文的入口 apply_write
  turns    聊天的一句话：里面的改动算在它头上，整句退回
  activity 这本书有没有 AI 的活在跑
  changelog、restore、change_names  记账的触发器、倒着还原、清单里的名字（只给上面几个用）
  filewrites  章文件和 book.db 一起成、一起退，断电也一样
  relocate 把全部的书复制到另一个文件夹
  transcript  会话文件：追加、当前这一支、退回、分叉、搜索
  state    最近打开、看过的章（book.db）和 用量.jsonl

这里只做 id 的输入校验，不做 Agent 沙盒（现在 Agent 没有文件/命令工具）。
删一本小说 = 删一个目录。
"""

from . import (  # noqa: F401  让 storage.cardstore 等可用
    activity,
    authors,
    cardstore,
    changes,
    chapterstore,
    files,
    ids,
    marks,
    novels,
    refs,
    shelf,
    state,
    timeline,
    transcript,
    turns,
    volumestore,
)
