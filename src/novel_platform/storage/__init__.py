"""所有文件访问都在这个包里：别的模块不接触文件路径，调用方 `from novel_platform.storage import plan, docs, ...`
再用 `plan.read_card(...)` 这样的写法。一本小说一个目录：

  novel.json      书名、创建时间
  设定/           每份设定一个 md（份数和文件名以 prompts/worldbuild_guide.json 的 docs 为准）
  规划/卷01/      卷纲.md 是卷纲（自由文本）
  规划/卷01/故事卡/  每张故事卡一个 <编号>.md，位置和状态写在 front matter
  规划/卷01/故事卡/<编号>/  这张卡下的章，每章一个 NNNN.md，第一行是 "# 标题"
  checkpoints.db  LangGraph 的断点（流程运行时的暂存，不是作品内容）

子模块各管一件事：
  files    读写文本、jsonl、全局文件锁
  novels   小说目录的增删改查、断点库、页面选的模型
  docs     设定（按类别文件夹存）、派系与人物
  plan     卷、卷纲、故事卡、章
  refs     内容引用（ref）的解析，按种类读、写、删
  changes  写盘入口 apply_write：记改动、标作者、交撤销仓库；撤销
  undo     进程内撤销仓库
  state    state.json（进度、上次位置、已看章数）和 用量.jsonl

这里只做 id 的输入校验，不做 Agent 沙盒（现在 Agent 没有文件/命令工具）。
断点放在小说目录里，删一本小说 = 删一个目录。
"""

from . import changes, docs, files, novels, plan, refs, state, undo  # noqa: F401  让 storage.plan 等可用
