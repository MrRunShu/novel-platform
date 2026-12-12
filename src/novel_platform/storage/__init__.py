"""所有文件访问都在这个包里：别的模块不接触文件路径，调用方 `from novel_platform.storage import plan, docs, ...`
再用 `plan.read_card(...)` 这样的写法。一本小说一个目录：

  book.db         SQLite：书（书名、创建时间、世界观进度、上次位置）、卷（含卷纲）、故事卡（含卡纲）、章的记录，
                  设定、派系、人物，作者标记，看过的章
  chapters/       章的正文，每章一个 <章id>.md，第一行是 "# 标题"
  会话/            聊天记录，一个对话一个 <对话id>.jsonl（不是作品内容）
  改动记录.jsonl、用量.jsonl  追加型的记录

子模块各管一件事：
  files    读写文本、jsonl、全局文件锁
  db       每本书一个 SQLite 库的引擎与会话；models 是它的表
  novels   小说目录和书对象的增删改查、库会话、断点库、页面选的模型
  ids      全书所有对象共用的 id 空间
  docs     设定、派系与人物（库里的对象，派系的整份文本与结构互转）
  plan     卷、卷纲、故事卡、章（库里的记录和章正文文件）
  refs     内容引用（ref）的解析，按种类读、写、删
  marks    作者标记表的存取（在调用方的事务里）
  changes  写盘入口 apply_write：记改动、标作者、交撤销仓库；撤销
  undo     进程内撤销仓库
  turns    按句记下 AI 的改动、退回还原（存在库里）
  transcript  会话文件：追加、当前这一支、退回、分叉、搜索
  state    进度、上次位置、看过的章（book.db）和 用量.jsonl

这里只做 id 的输入校验，不做 Agent 沙盒（现在 Agent 没有文件/命令工具）。
断点放在小说目录里，删一本小说 = 删一个目录。
"""

from . import changes, docs, files, ids, marks, novels, plan, refs, state, transcript, undo  # noqa: F401  让 storage.plan 等可用
