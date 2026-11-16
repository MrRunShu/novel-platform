# 网文自动生成平台

AI 辅助的中文网文写作工具，个人自用。每本小说一个独立目录：书名、按类别存放的设定（含派系和人物）、分卷的卷纲和故事卡、故事卡下的章。围绕一张张故事卡，一章一章流式生成；也可以在页面里和 AI 聊，让它改内容、新建节点、带着走世界观补完。

术语见 [CONTEXT.md](CONTEXT.md)。

## 运行

```bash
pip install -e ".[dev]"
cp .env.example .env        # 填入 DEEPSEEK_API_KEY
uvicorn --factory novel_platform.app:create_app
```

打开 http://127.0.0.1:8000 。必须用 `-e`（可编辑安装）：前端文件按源码目录的相对位置找，装进 site-packages 后找不到。

前端是 `frontend/` 下的 Vue 3，不用打包、没有 npm：依赖（vue、vue-router、marked、dompurify、fetch-event-source）和字体经 CDN 加载（见 `frontend/index.html` 的 import map），所以**首次打开需要联网**。

环境变量（写在 `.env`，也可直接设）：

| 变量 | 含义 |
|---|---|
| `DEEPSEEK_API_KEY` | 用 DeepSeek 时必填，调用模型时才检查 |
| `DEEPSEEK_MODEL` | 默认 `deepseek-chat` |
| `LLM_PROVIDER` | `deepseek`（默认）或 `google`；页面里也可以切换，选择存在数据目录的 `settings.json`（只存提供方和型号，密钥只在 `.env`） |
| `GOOGLE_API_KEY`、`GOOGLE_MODEL` | 用 google 时填，型号请查 Google 官方文档 |
| `DATA_DIR` | 小说目录，默认 `data/novels`，相对启动时的工作目录 |

## 目录结构

```
src/novel_platform/
  app.py            应用工厂、异常到状态码的映射、挂载 frontend/
  api_books.py      书的内容路由：书架、设定、派系和人物、卷、故事卡、章
  api_meta.py       总览、上次位置、撤销、模板表、模型选择
  api_flow.py       流程路由（世界观补完、卷纲、故事卡生成）
  api_stream.py     流式路由：写章（SSE）、停止，聊天的发话、回答、历史
  api_common.py     各路由文件共用的入口字段类型和取 service 的依赖
  service.py        用户动作的编排：流程的启动、回复、查询，建书删书
  flow_graph.py     合并后的流程图（LangGraph）：问几轮 -> 起草 -> 写盘
  flow_tasks.py     流程图的任务配置表：世界观每一站、卷纲、故事卡各一条
  world_replies.py  流程暂停时作者回复的形状（按 action 判别）
  discussion.py     问答讨论的共用零件
  write_chapter.py  流式写一章：新写、续写、重写，边写边自动存盘，可停
  chat.py           聊天 agent 与 ChatManager（进程内记忆）
  chat_tools.py     聊天 agent 的工具：读改内容、按模板建节点、问作者、启动写章和补完
  scope.py          scope（world / volume:<NN> / card:<NN>:<编号>）的解析
  templates.py      节点模板表与按模板创建节点，校验在一处
  context.py        把设定、卷纲、故事卡整理成给模型的文本（纯函数）
  parsing.py        解析模型回复，验收指导文件
  llm.py            取模型（DeepSeek / Google）和所有角色共用的一次调用 ask()、模型选择
  usage.py          token 用量记录（模型回调）
  overview.py       总览页和书架要的聚合数据（只读）
  next_step.py      下一步该做什么：用规则算，不调模型
  config.py         读 .env 与环境变量
  errors.py         自定义异常（NotFound、InvalidInput、LLMError、AgentOutputError）
  storage/          所有文件访问都在这里，别的模块不碰路径
    files.py          读写文本、jsonl、全局文件锁
    novels.py         小说目录的增删改查、断点库、页面选的模型
    docs.py           设定（按类别文件夹存）、派系与人物的拆分合并
    plan.py           卷、卷纲、故事卡、章
    refs.py           内容引用（ref）的解析，按种类读、写、删
    changes.py        写盘入口 apply_write：记改动、标作者、交撤销仓库；撤销
    undo.py           进程内撤销仓库
    state.py          state.json 与 用量.jsonl
  prompts/          提示词和指导文件
    worldbuild_guide.json  设定清单（名字、类别、写什么）和世界观补完的步骤、固定问题
    plan_guide.json        卷纲、故事卡的指导
    templates.json         节点模板表
    *.md                   各角色的提示词（起草、追问、写章、聊天、章概要、写作技巧）
frontend/
  index.html        入口，含 import map
  css/              tokens.css（设计变量）、components.css
  js/
    main.js、router.js、api.js、stream.js   启动、路由、请求、SSE
    pages/          Shelf（书架）、Overview（总览）、Node（世界观里的节点）、Volume（整卷）、Card（故事卡）
    components/     页面框架、纲块、聊天面板与输入框、问题卡和确认卡、写章页脚等通用组件
    stores/         novel.js（当前书的数据）、chat.js
    chatSession.js、flowSession.js、writeSession.js   一个对话、一次流程、一次流式写章的状态
    其余小模块：nodes、people、markdown、position、format、cardFilter、chapterInfo、autogrow、clipboard
tests/              pytest，全部用假模型
```

## 数据目录

`DATA_DIR`（默认 `data/novels`）下每本小说一个目录 `<id>/`，id 是 32 位小写十六进制：

```
novel.json                          书名、创建时间
设定/<类别>/<名字>.md                 文件夹=类别，文件=一份设定；派系也是一份设定（在“角色设计”下）
规划/卷NN/卷名.txt                    卷名（可无）
规划/卷NN/卷纲.md
规划/卷NN/故事卡/<编号>.md             故事卡（位置、状态、来源写在文件开头）
规划/卷NN/故事卡/<编号>/NNNN.md       这张卡下的章，NNNN 是本卡第几章，第一行是 “# 标题”
state.json                          进度、上次位置、各卡已看章数
改动记录.jsonl                       谁改了什么（撤销仓库在进程内，重启后撤销不了）
用量.jsonl                           每次模型调用的 token 数，带“块”名
作者标记.json                        每段内容是 ai 还是 user 写的
checkpoints.db                      流程暂停时的断点，不是作品内容
```

数据目录根下另有 `settings.json`，记页面选的模型。聊天记忆只在进程内，不落盘。

## 测试与格式化

```bash
python -m pytest
ruff format
```

测试全部使用假模型，不需要 key、不花钱。前端没有自动化测试，靠手点验证。

## API 概览

都在 `/api` 下；`{id}` 是小说 id，`{vol}` 是两位卷号。错误体是 `{error: 异常类名, detail}`。

**api_books.py**

| 方法与路径 | 说明 |
|---|---|
| `GET /novels`、`POST /novels` | 书架列表；新建一本（`{title}`） |
| `GET/PUT/DELETE /novels/{id}` | 读元数据；改书名；删除 |
| `GET /novels/{id}/docs` | 读全部设定（含是否有内容、每段作者） |
| `PUT /novels/{id}/docs/{name}` | 写一份设定（`{body}`） |
| `POST /novels/{id}/factions` | 新增派系 |
| `POST /novels/{id}/docs/{name}/people` | 在某派系下新增人物 |
| `PUT /novels/{id}/docs/{name}/people/{person}` | 写一个人物（须已存在） |
| `GET/POST /novels/{id}/volumes` | 卷列表；新建一卷 |
| `PUT /novels/{id}/volumes/{vol}` | 改卷名 |
| `GET/PUT /novels/{id}/volumes/{vol}/outline` | 读写卷纲 |
| `GET/POST /novels/{id}/volumes/{vol}/cards` | 故事卡列表；新建 |
| `GET/PUT/DELETE .../cards/{card_id}` | 读、写、删一张卡（删卡连带删它下面的章） |
| `PUT .../cards/{card_id}/status` | 改状态（施工中 / 已完成） |
| `POST .../cards/{card_id}/seen` | 记作者已看到第几章 |
| `GET .../cards/{card_id}/chapters` | 这张卡下全部章 |
| `PUT .../cards/{card_id}/chapters/{no}` | 手改一章 |

**api_meta.py**

| 方法与路径 | 说明 |
|---|---|
| `GET /novels/{id}/overview` | 总览：进度、最近改动、用量、下一步确认卡 |
| `PUT /novels/{id}/last-position` | 记“上次停在”哪个页面 |
| `POST /novels/{id}/undo/{change_id}` | 撤销一次改动（仅本次进程内有效） |
| `GET /templates` | 节点模板表 |
| `GET/PUT /model` | 读、选模型提供方和型号 |

**api_flow.py**（前缀 `/novels/{id}/flows`）

| 方法与路径 | 说明 |
|---|---|
| `POST /start` | 开始流程：`{scope, queue, idea, skip_questions}`，scope 是 `world` 或 `volume:<NN>`，queue 是依次要做的任务 id |
| `GET /pending?scope=` | 读当前暂停 |
| `POST /reply?scope=` | 回复暂停：answer / skip / rest_auto / back_round / discard / retry |

同一条流程（小说 + scope）同一时间只能有一次在进行。

**api_stream.py**（流式接口返回 SSE）

| 方法与路径 | 说明 |
|---|---|
| `POST /novels/{id}/volumes/{vol}/cards/{card_id}/chapters/write` | 流式写章：`{mode: new\|continue\|rewrite, no?, idea}` |
| `POST .../chapters/stop` | 停止这张卡正在写的章 |
| `POST /novels/{id}/chat/{scope}` | 聊天发话：`{text, quote?, modifier?}`，SSE 事件流 |
| `POST /novels/{id}/chat/{scope}/answer` | 回答聊天里等着的问题卡或确认卡 |
| `GET /novels/{id}/chat/{scope}` | 读聊天历史（进程内，重启清空） |
