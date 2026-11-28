# 网文自动生成平台

AI 辅助的中文网文写作工具，个人自用。每本小说一个独立目录和一个 SQLite 库：书名、按类别存放的设定（含派系和人物）、分卷的卷纲和故事卡、故事卡下的章。围绕一张张故事卡，一章一章流式生成；也可以在页面里和 AI 聊，让它改内容、新建节点、带着走世界观补完。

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
  app.py            应用工厂（入口 novel_platform.app:create_app）、异常到状态码的映射、挂载 frontend/
  service.py        用户动作的编排：流程的启动、回复、查询，建书删书
  templates.py      节点模板表与按模板创建节点，校验在一处
  overview.py       总览页和书架要的聚合数据（只读）
  config.py         读 .env 与环境变量
  errors.py         自定义异常（NotFound、InvalidInput、LLMError、AgentOutputError）
  api/              HTTP 路由，只做入口字段校验和转交 service
    books.py          书的内容路由：书架、设定、派系和人物、卷、故事卡、章
    meta.py           总览、上次位置、撤销、模板表、模型选择
    flow.py           流程路由（世界观补完、卷纲、故事卡生成）
    stream.py         流式路由：写章（SSE）、停止，聊天的发话、回答、历史
    lines.py          线库路由：线、线上的记录、待确认的采纳与拒绝
    people.py         人物页路由：状态、资源、资源变化
    test_input.py     测试用补充输入的路由，只在 NOVEL_TEST_INPUTS=1 时挂载
    common.py         各路由文件共用的入口字段类型和取 service 的依赖
  flow/             流程：世界观补完、卷纲、故事卡生成共用的一张图及其配套
    graph.py          合并后的流程图（LangGraph）：问几轮 -> 起草 -> 写盘
    tasks.py          流程图的任务配置表：世界观每一站、卷纲、故事卡各一条
    world_replies.py  流程暂停时作者回复的形状（按 action 判别）
    discussion.py     问答讨论的共用零件
    world_extras.py   世界观补完起草回复里设定文件之外的结构块，按标签交给各自的处理函数
    next_step.py      下一步该做什么：用规则算，不调模型
  chat/             聊天
    agent.py          聊天 agent 与 ChatManager（进程内记忆）
    tools.py          聊天 agent 的工具：读改内容、按模板建节点、问作者、启动写章和补完
    scope.py          scope（world / volume:<卷id> / card:<卡id>）的解析
  llm/              模型与提示词
    client.py         取模型（DeepSeek / Google）和所有角色共用的一次调用 ask()、模型选择
    parsing.py        解析模型回复，验收指导文件
    context.py        把设定、卷纲、故事卡整理成给模型的文本（纯函数）
    usage.py          token 用量记录（模型回调）
    book_names.py     起书名
    test_input.py     测试用补充输入：按角色名存补充文字、干跑开关（只在内存里，见下文）
  writing/          写章
    write_chapter.py  流式写一章：新写、续写、重写，边写边自动存盘，可停
    bundle.py         写章组件：这一章开写时交给模型的分段
    chapter_check.py  写完后的程序检查：字数、不发清单、是否写到章末
    lines_update.py   写完后更新：提线记录、资源变化、新线候选（待确认）
  planning/         规划：给卷纲、故事卡出方案
    annotate.py       按作者对章计划的批注，让 AI 改对应的格子
    outline_cards.py  卷纲落笔后把“关键故事卡”点子放成建议卡
    plan_card.py      对一张故事卡让 AI 规划章表
    plan_outline.py   卷纲的方向和草稿
  storage/          所有文件和库的访问都在这里，别的模块不碰路径
    files.py          读写文本、jsonl、全局文件锁
    db.py             每本书一个 SQLite 引擎与会话、建库与按版本升级（_UPGRADES）
    models.py         book.db 的表（SQLAlchemy ORM）
    ids.py            12 位对象 id 的生成与形状校验、引用字符串 类型:id
    novels.py         小说目录与书对象的增删改查、库会话、断点库、页面选的模型
    docs.py           设定、派系、人物，派系整份文本与结构的互转
    plan.py           卷、卷纲、故事卡、章（章正文在 chapters/<章id>.md）
    refs.py           内容引用（ref）的解析，按种类读、写、删
    marks.py          作者标记表的存取
    changes.py        写盘入口 apply_write：记改动、标作者、交撤销仓库；撤销
    undo.py           进程内撤销仓库
    abilities.py、ability_proposal.py  能力与规则（每本书一份整存整取）及其待确认提议
    cardplan.py       一张卡的规划层：终点、章计划、转折点和人物状态变化
    lines.py          线、线上的记录
    outline_plan.py   AI 提的方向和卷纲草稿（等作者批准）
    pending.py        待确认项（线、线记录、资源、资源变化）的采纳与拒绝
    plan_undo.py      章计划批注的撤销（按 change_id 存改前后的值）
    planview.py       章计划转成警告和文字版（纯函数）
    proposals.py      待确认项和线引用的清理（收 Session）
    resources.py      人物的状态、资源及其变化
    units.py          故事单元的存取和章增删时的自动调整
    state.py          书的进度（世界观补完、上次位置）、看过的章、用量.jsonl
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
    其余小模块：nodes（节点页和各处的路由、ref）、cardVolume（卡 id 查所在卷）、people、markdown、position、format、cardFilter、chapterInfo、chapterPage、navigation、autogrow、clipboard、uiScale
tests/              pytest，全部用假模型
```

## 测试用补充输入

开发时想给某一类模型调用多贴一段文字（前面各卷概要、前文、检索片段等），又不想往库里录假数据，用这个。默认关闭，没设环境变量时这些路径都是 404。

启动（PowerShell）：

```powershell
$env:NOVEL_TEST_INPUTS="1"; uvicorn --factory novel_platform.app:create_app
```

给某个角色贴文字（角色名取 `src/novel_platform/prompts/*.md` 的文件名，如 `plan_chapters`、`plan_chapter_draft`）：

```powershell
Invoke-RestMethod -Method Put -Uri http://127.0.0.1:8000/api/test-input/plan_chapters -ContentType "application/json; charset=utf-8" -Body '{"text": "第一卷：主角入山拜师。"}'
```

```bash
curl -X PUT http://127.0.0.1:8000/api/test-input/plan_chapters -H "Content-Type: application/json" -d '{"text": "第一卷：主角入山拜师。"}'
```

之后这个角色的每次模型调用，最后一条用户消息末尾会多出一行 `【测试补充，不属于这本书】` 和你贴的文字。`GET /api/test-input` 看现有补充，`DELETE /api/test-input/{role}` 删掉一条。

干跑（只返回将要发给模型的完整提示词，不调模型）：`PUT /api/test-input-dry-run`，请求体 `{"on": true}`；关掉用 `{"on": false}`。开着时，走 `ask()` 的规划类接口（如 `/plan/generate`）返回 200 和 `{"dry_run": true, "system": "...", "user": "..."}`。

写章这条链上的角色（`plan_chapter_draft`、`chapter_summary`、`line_update`、`chapter_check`）不参与干跑：补充文字照样拼进去，但模型照常调用。因为写章走 SSE，调用前后会改库、清状态，干跑会留下副作用；想看写章的提示词，请用 `GET .../chapters/{id}/bundle` 预览。

数据只在进程内存里，不写库、不写书的目录，重启即清。聊天 agent 不走这条路（它直接用 langgraph 调模型），贴了也不生效。

## 溢出检查

```bash
python tests/overflow_check/run_overflow_check.py
```

退出码：0 = 没有溢出，1 = 发现溢出，2 = 检查没跑成。大约 1 到 2 分钟。

## 数据目录

`DATA_DIR`（默认 `data/novels`）下每本小说一个目录 `<id>/`，id 是 32 位小写十六进制：

```
book.db                             SQLite（SQLAlchemy ORM），作品内容都在这里：
                                      books（书名、创建时间、世界观补完进度、上次位置）
                                      volumes（含卷纲）、cards（含卡纲、建议位置、状态、来源）
                                      chapters（元数据：所属卡、顺序、partial/done、来源）
                                      docs（设定）、factions（含介绍）、people
                                      author_marks（每段是 ai 还是 user 写的）、seen_chapters（卡页看过的章）
                                      schema_info（结构版本号，升级见 storage/db.py 的 _UPGRADES）
chapters/<章id>.md                  章正文，第一行是 “# 标题”（重写时另存 <章id>.md.bak）
checkpoints.db                      流程暂停时的断点，不是作品内容
改动记录.jsonl                       谁改了什么（撤销仓库在进程内，重启后撤销不了）
用量.jsonl                           每次模型调用的 token 数，带“块”名
```

卷、故事卡、章、设定、派系、人物各有 12 位小写字母数字的随机 id（`storage/ids.py` 的 `ID_LEN`），全书唯一、不变；界面不显示，网址和引用里用。“第 N 卷”“第 N 章”是顺序算出来的，不存。引用统一写成 `类型:id`：`doc:`、`faction:`、`person:`、`outline:<卷id>`、`card:`、`chapter:`（解析在 `storage/refs.py`）。

数据目录根下另有 `settings.json`，记页面选的模型。聊天记忆只在进程内，不落盘。

旧格式（`novel.json`、`state.json`、`作者标记.json`、`设定/`、`规划/` 目录）新代码不读。三本旧书已经一次性迁入 `book.db`，旧文件保留在原目录作备份；迁移前的整体备份在 `data/_backup_20261116_premigrate/`（`data/` 被 git 忽略）。迁移脚本不在仓库里。

## 测试与格式化

```bash
python -m pytest
ruff format
```

测试全部使用假模型，不需要 key、不花钱。前端没有自动化测试，靠手点验证。

## API 概览

都在 `/api` 下；`{id}` 是小说 id（32 位十六进制），`{volume}`、`{card_id}`、`{chapter_id}`、`{doc_id}` 等是 12 位对象 id。错误体是 `{error: 异常类名, detail}`。

**api/books.py**

| 方法与路径 | 说明 |
|---|---|
| `GET /novels`、`POST /novels` | 书架列表；新建一本（`{title}`，自带第 1 卷） |
| `GET/PUT/DELETE /novels/{id}` | 读元数据；改书名；删除 |
| `GET /novels/{id}/docs` | 设定和派系的列表，每项带 `id`、`kind`（doc / faction）、`name`、`category`、`text`、`has_content`、每段作者 `authors`；派系多带结构化的 `people`（`id`、`name`、`tags`、`body`），其 `text` 是介绍加人物小节的整段 Markdown |
| `PUT /novels/{id}/docs/{doc_id}` | 整份写一份设定或派系（`{body}`；人物 id 不行；派系的整份文本不能为空） |
| `PUT /novels/{id}/docs/{faction_id}/intro` | 只改派系介绍（`{body}`，可为空），人物不动 |
| `POST /novels/{id}/factions` | 新增派系（`{name, intro}`），返回 `{ref, change_id, id}` |
| `POST /novels/{id}/docs/{faction_id}/people` | 在某派系下新增人物（`{name, body}`），返回 `{ref, change_id, id}` |
| `PUT /novels/{id}/docs/{faction_id}/people/{person_id}` | 写一个人物（须已存在，不能改名） |
| `GET/POST /novels/{id}/volumes` | 卷列表；新建一卷，返回 `{id}` |
| `PUT /novels/{id}/volumes/{volume}` | 改卷名（空串清除） |
| `GET/PUT /novels/{id}/volumes/{volume}/outline` | 读写卷纲 |
| `GET/POST .../volumes/{volume}/cards` | 故事卡列表；新建（`{position, body}`），返回 `{id, change_id}` |
| `GET/PUT/DELETE .../cards/{card_id}` | 读、写、删一张卡（删卡连带删它下面的章，不能撤销；读带 `target_words`、`chapter_plan`） |
| `PUT .../cards/{card_id}/status` | 改状态（施工中 / 已完成） |
| `POST .../cards/{card_id}/seen` | 把这张卡现在所有写完的章记为看过 |
| `GET .../cards/{card_id}/chapters` | 这张卡下全部章（带 `id`、顺序、`partial`、作者） |
| `PUT .../cards/{card_id}/chapters/{chapter_id}` | 手改一章（没写完的章不能改） |
| `DELETE .../cards/{card_id}/chapters/{chapter_id}` | 删一章，直接删、不能撤销；这张卡正在写章时 400 |

**api/meta.py**

| 方法与路径 | 说明 |
|---|---|
| `GET /novels/{id}/overview` | 总览：进度、最近改动、用量、下一步确认卡 |
| `PUT /novels/{id}/last-position` | 记“上次停在”哪个页面 |
| `POST /novels/{id}/undo/{change_id}` | 撤销一次改动（仅本次进程内有效；change_id 是 12 位十六进制） |
| `GET /templates` | 节点模板表 |
| `GET/PUT /model` | 读、选模型提供方和型号 |

**api/flow.py**（前缀 `/novels/{id}/flows`）

| 方法与路径 | 说明 |
|---|---|
| `POST /start` | 开始流程：`{scope, queue, idea, skip_questions}`，scope 是 `world` 或 `volume:<卷id>`，queue 是依次要做的任务 id |
| `GET /pending?scope=` | 读当前暂停 |
| `POST /reply?scope=` | 回复暂停：answer / skip / rest_auto / back_round / discard / retry |

同一条流程（小说 + scope）同一时间只能有一次在进行。

**api/stream.py**（流式接口返回 SSE）

| 方法与路径 | 说明 |
|---|---|
| `POST /novels/{id}/volumes/{volume}/cards/{card_id}/chapters/write` | 流式写章：`{mode: new\|continue\|rewrite, chapter_id?, idea}`；continue、rewrite 要带 `chapter_id` |
| `POST .../chapters/stop` | 停止这张卡正在写的章 |
| `POST /novels/{id}/chat/{scope}` | 聊天发话：`{text, quote?, modifier?}`，SSE 事件流；scope 是 `world`、`volume:<卷id>` 或 `card:<卡id>` |
| `POST /novels/{id}/chat/{scope}/answer` | 回答聊天里等着的问题卡或确认卡 |
| `GET /novels/{id}/chat/{scope}` | 读聊天历史（进程内，重启清空） |

## 聊天 agent

六个工具：`read_content`、`edit_content`、`create_node`、`ask_user`、`start_write_chapter`、`start_worldbuild`。ref 用 `类型:id`（见上）。ref 格式不对或库里找不到时，工具把原因回给模型，提示从上下文括号里原样复制 ref 重试。聊天不能删除任何东西；整份改派系时人物集合必须不变。事件：`token`、`changed`、`node_created {ref, id, name, change_id, kind, category?}`、`open_write`、`open_world`、`card`、`done`、`error`。

## 前端的 id 约定

界面不显示任何 id。`js/nodes.js` 管节点页的 ref（`world`、`doc:<id>`、`faction:<id>`、`person:<id>`，前端另有 `category:<类别名>`）和各处路由，`hideRefs` 把后端改动说明里的 ref 换成对象种类的名称；聊天事件和确认卡只给卡 id，而卡页路由要卷 id，由 `js/cardVolume.js` 的 `findCardVolume` 查（扫各卷的卡并缓存）。

## 已知限制

- RAG 下一轮做；“接入正文”和全书章号下一轮做。
- 没有删卷。
- DeepSeek 流式调用的 token 用量没有验证过。
