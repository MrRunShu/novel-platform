# 网文自动生成平台

AI 辅助的中文网文写作工具，个人自用。每本小说一个独立目录和一个 SQLite 库：书名、世界观（各类设定、人物、力量体系，和它们从哪一章起变成什么样）、分卷的卷纲和故事卡、故事卡下的章。围绕一张张故事卡，一章一章流式生成；也可以在页面里和 AI 聊，让它改内容、加设定，聊世界观、聊整卷、聊故事卡都是直接聊。

## 运行

```bash
pip install -e ".[dev]"
cp .env.example .env        # 可以不改
uvicorn --factory novel_platform.app:create_app
```

打开 http://127.0.0.1:8000 ，在左边的「设置」里选服务商、填 API 密钥、选模型，填完立刻能用。密钥存在系统的钥匙串里（Windows 是凭据管理器），不写进任何文件。连上 Google Gemini 才有写作技巧检索，建索引和每次检索都会调用它的向量接口；没连，其余照常。必须用 `-e`（可编辑安装）：前端文件按源码目录的相对位置找，装进 site-packages 后找不到。

前端是 `frontend/` 下的 Vue 3，不用打包、没有 npm：依赖（vue、vue-router、marked、dompurify、fetch-event-source）和字体经 CDN 加载（见 `frontend/index.html` 的 import map），所以**首次打开需要联网**。

环境变量（写在 `.env`，也可直接设）：

| 变量 | 含义 |
|---|---|
| `SKILLS_DIR` | 可选。写作技巧库的文件夹，默认是源码里的 `prompts/skills`；向量索引缓存 `.index.npz` 也存在这里面 |
| `DATA_DIR` | 小说目录，默认 `data/novels`，相对启动时的工作目录 |
| `SETTINGS_DIR` | 可选。设置放的文件夹，默认在系统的用户目录下（Windows 是 `%LOCALAPPDATA%\novel-platform`） |

## 目录结构

```
src/novel_platform/
  app.py            应用工厂（入口 novel_platform.app:create_app）、异常到状态码的映射、挂载 frontend/
  service.py        用户动作的编排：建书删书删卡、采纳、按批注改
  overview.py       总览页和书架要的聚合数据（只读）
  next_step.py      下一步该做什么：用规则算，不调模型
  config.py         读 .env 与环境变量
  errors.py         自定义异常（NotFound、InvalidInput、LLMError、AgentOutputError）
  api/              HTTP 路由，只做入口字段校验和转交 service
    books.py          书的内容路由：书架、卷、故事卡、章
    world.py          世界观页的路由：种类、设定、人物、力量体系、变化记录、待确认的；world_shapes.py 是页面的叫法和存储的格子互换
    meta.py           总览、撤销
    settings.py       设置：服务商、模型分配、自动压缩
    route.py、chapter_plans.py  剧情路线图（看，加、改、删一步）；分章（开始、看方案、采纳、不要）
    stream.py         流式路由：写章（SSE）、停止，聊天的发话、回答、历史
    lines.py          线库路由：故事线（点就是路线图的步）、伏笔、待确认的采纳与拒绝
    stages.py、volumes.py  阶段卡：调分界、改字、梗概展开成草稿；卷：建、改、问卷纲、升级
    test_input.py     测试用补充输入的路由，只在 NOVEL_TEST_INPUTS=1 时挂载
    common.py         各路由文件共用的入口字段类型和取 service 的依赖
  chat/             聊天
    agent.py          聊天 agent 与 ChatManager（进程内记忆）
    tools.py、work_tools.py  聊天 agent 的工具：读改内容、存设定、卷纲、阶段卡、故事线，问作者；让 AI 在后台干活
    page.py           作者在哪一页（world / lines / volume:<卷id> / card:<卡id>），带哪些材料
    todo.py           正有事在问他时，这句话先由程序过一遍；reports.py 大活做完的交代
  llm/              模型与提示词
    client.py         所有角色共用的一次模型调用 ask()，调用失败的说法
    providers.py      服务商表和四种接口：建模型、列模型
    models.py         六项任务各用哪个模型、容量、压缩点
    skill_search.py   技巧检索的向量接口，跟着 Google 的密钥走
    parsing.py        解析模型回复，验收指导文件
    context.py        把设定、卷纲、故事卡整理成给模型的文本（纯函数）
    usage.py          token 用量记录（模型回调）
    test_input.py     测试用补充输入：按角色名存补充文字、干跑开关（只在内存里，见下文）
  writing/          写章
    write_chapter.py  写章的活：一章章写，写完阶段、整张卡连读，停和接着做
    draft.py          写出一章的正文：重对停在哪、想、流式写、落笔
    bundle.py         写章材料 Material：想、写、改能看到什么只在这里挑
    facts.py          写到这一章为止定下的事，给检查和更新用（看得到秘密和状态）
    check.py          找一章的毛病：能数的程序数，别的问审核模型；不让改稿的人看到秘密
    revise.py         照毛病只改那几段：搜技巧、守住作者写过的段落和字数
    polish.py         查和改的循环，最多两轮；三层检查都走它，改不好的进问题表
    review.py         写完阶段、整张卡以后看什么，和整张卡的收尾（伏笔、升档）
    chapter_update.py 写后更新：概述、对照打算、变化、新出场的人（待确认），把步归到故事线
    rework.py         作者对正文提意见，和只改正文的几段
    desk.py           一件写章的活里各步共用的东西
  planning/         分章、阶段卡、卷纲
    chapters.py       分章的一条路：后台活、停和接着做、生效，作者改过章纲以后重对停在哪
    chapter_ai.py     分章问模型的三件事：步归成章、每章的章纲、重对停在哪
    stages.py         阶段卡：调分界以后重写名称、改字、梗概展开成草稿、两个阶段之间写了一件事
    volume_plan.py    卷纲怎么来：问三件、别的由 AI 写、用之前补一次；volume_ai.py 问模型的两件事
    volume_text.py    卷纲写给模型看是什么样；world_text.py 这本书的底子写成文字
    promote.py        把一张故事卡升级为卷：只问一件，别的由 AI 反推
    step_text.py      路线图上的步写成给模型看的话
  storage/          所有文件和库的访问都在这里，别的模块不碰路径
    files.py          读写文本、jsonl、全局文件锁
    db.py             每本书一个 SQLite 引擎与会话、建库与按版本升级
    upgrades.py       每一次升级的具体步骤（STEPS）
    models.py         book.db 的表（SQLAlchemy ORM）
    ids.py            12 位对象 id 的生成与形状校验、引用字符串 类型:id
    novels.py         小说目录与书对象的增删改查、库会话
    app_settings.py   全软件一份的设置；API 密钥存进系统钥匙串
    kinds.py、entries.py、characters.py  设定的种类、一条设定和它的小规则、一个人物和他的能力、状态、资源、关系
    setting_edit.py   改设定的入口：直接改、提议、点头、忽略、删
    setting_changes.py  从哪一章起变成什么样；setting_history.py 列出变化记录
    setting_view.py   设定的读口 read(谁看, 故事走到哪)：作者、规划、检查、写章各看得到什么只在这里定
    setting_fields.py、setting_text.py  格子的校验和名字；一条设定写成文字
    shelf.py          卷和故事卡的排列：建、删、挪、升格、撤销升格（只有它改先后；卡可以不属于任何卷）
    timeline.py       故事的先后和全书第几章（只读，现算）
    volumestore.py、cardstore.py、chapterstore.py  卷、故事卡、章各自的格子（章正文在 chapters/<章id>.md）
    mdsections.py     卡纲、卷纲分节文字的纯函数；checks.py 共用的格子校验
    refs.py           内容引用（ref）的解析，按种类读、写
    marks.py          作者标记表的存取
    authors.py        每段文字是谁写的
    paragraphs.py     章正文的一段段：切开、谁写的、换掉几段
    book_style.py     这本书的写法四格
    changes.py        一次改动：开、续记、撤、恢复、列出来；改全文的入口 apply_write
    turns.py          聊天的一句话：里面的改动算在它头上，整句退回
    activity.py       这本书有没有 AI 的活在跑
    changelog.py、restore.py、change_names.py  记账的触发器、倒着还原、清单里的名字
    filewrites.py     章文件和 book.db 一起成、一起退，断电也一样
    abilities.py      力量体系（每本书一份整存整取）和 AI 对它提的待确认改动
    route.py（和 route_graph、route_order、route_cells）  剧情路线图：阶段、步、步和章的对应
    chapter_plans.py  分章方案：哪些章不动、哪几段步要分，采纳时换进章表
    reworks.py        照作者意见改好、等他定要不要的正文
    card_proposals.py 一张卡、一章名下等作者确认的东西
    lines.py、seeds.py  故事线（点就是路线图的步）、伏笔
    volumes.py        卷纲的十一格和读者盼着的大事
    pending.py        待确认项（线、设定）的采纳与拒绝
    proposals.py      一章、一张卡名下待确认的：列出来、清理（收 Session）
    state.py          上次打开、看过的章、用量.jsonl
  prompts/          提示词和指导文件
    *.md                   各角色的提示词（分章、写章、查和改、聊天、写作技巧）；writing_style.md 是文风
    ai_words.json          AI 爱用的套话，各自一章最多几次
frontend/
  index.html        入口，含 import map
  css/              tokens.css（设计变量）、components.css
  js/
    main.js、router.js、api.js、stream.js   启动、路由、请求、SSE
    pages/          Shelf（书架）、Overview（总览）、Node（世界观）、Volume（整卷）、Card（故事卡）
    components/     页面框架、纲块、聊天面板与输入框、问题卡和确认卡等通用组件
    stores/         novel.js（当前书的数据）、chat.js
    chatSession.js   一个对话的状态
    其余小模块：nodes（节点页和各处的路由、ref）、markdown、format、cardFilter、ideaDraft、navigation、autogrow、uiScale
tests/              pytest，全部用假模型
```

## 测试用补充输入

开发时想给某一类模型调用多贴一段文字（前面各卷概要、前文、检索片段等），又不想往库里录假数据，用这个。默认关闭，没设环境变量时这些路径都是 404。

启动（PowerShell）：

```powershell
$env:NOVEL_TEST_INPUTS="1"; uvicorn --factory novel_platform.app:create_app
```

给某个角色贴文字（角色名取 `src/novel_platform/prompts/*.md` 的文件名，如 `chapter_outline`、`chapter_write`）：

```powershell
Invoke-RestMethod -Method Put -Uri http://127.0.0.1:8000/api/test-input/chapter_outline -ContentType "application/json; charset=utf-8" -Body '{"text": "第一卷：主角入山拜师。"}'
```

```bash
curl -X PUT http://127.0.0.1:8000/api/test-input/chapter_outline -H "Content-Type: application/json" -d '{"text": "第一卷：主角入山拜师。"}'
```

之后这个角色的每次模型调用，最后一条用户消息末尾会多出一行 `【测试补充，不属于这本书】` 和你贴的文字。`GET /api/test-input` 看现有补充，`DELETE /api/test-input/{role}` 删掉一条。

干跑（只返回将要发给模型的完整提示词，不调模型）：`PUT /api/test-input-dry-run`，请求体 `{"on": true}`；关掉用 `{"on": false}`。开着时，走 `ask()` 的规划类接口（如 `/plan/generate`）返回 200 和 `{"dry_run": true, "system": "...", "user": "..."}`。

写章这条链上的角色（`chapter_think`、`chapter_write`、`chapter_check`、`chapter_revise`、`chapter_update` 等）不参与干跑：补充文字照样拼进去，但模型照常调用。因为写章走 SSE，调用前后会改库、清状态，干跑会留下副作用；想看写章的提示词，请用 `GET .../chapters/{id}/bundle` 预览。

数据只在进程内存里，不写库、不写书的目录，重启即清。聊天 agent 不走这条路（它直接调模型），贴了也不生效。

## 溢出检查

```bash
python tests/overflow_check/run_overflow_check.py
```

退出码：0 = 没有溢出，1 = 发现溢出，2 = 检查没跑成。大约 1 到 2 分钟。

## 数据目录

`DATA_DIR`（默认 `data/novels`）下每本小说一个目录 `<id>/`，id 是 32 位小写十六进制：

```
book.db                             SQLite（SQLAlchemy ORM），作品内容都在这里：
                                      books（书名、创建时间、流派和基调、力量体系）
                                      volumes（含卷纲）、cards（含卡纲、建议位置、状态、来源）
                                      chapters（元数据：所属卡、顺序、partial/done、来源）
                                      kinds（种类）、entries（设定）、entry_rules（小规则）
                                      characters（人物）、person_items（能力、状态、资源、关系）、setting_changes（变化）
                                      author_marks（每段是 ai 还是 user 写的）、seen_chapters（卡页看过的章）
                                      changes、change_log（每次改动和它改的每一格，撤销靠它）
                                      schema_info（结构版本号，升级步在 storage/upgrades.py）
chapters/<章id>.md                  章正文，第一行是 “# 标题”
会话/<会话id>.jsonl                  聊天记录，一个会话一个文件，一行一条
用量.jsonl                           每次模型调用的 token 数，带“块”名
```

卷、故事卡、章、设定、人物各有 12 位小写字母数字的随机 id（`storage/ids.py` 的 `ID_LEN`），全书唯一、不变；界面不显示，网址和引用里用。“第 N 卷”“第 N 章”是顺序算出来的，不存。引用统一写成 `类型:id`：`entry:`、`person:`、`system:`、`outline:<卷id>`、`card:`、`chapter:`（解析在 `storage/refs.py`）。

旧版软件的书（`book.db` 版本低于 30）不搬过来：书架上列出来、写明原因，点不开，文件夹里什么都不动。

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
| `GET /novels`、`POST /novels` | 书架列表；新建一本（`{title}`；新书没有卷） |
| `GET/PUT/DELETE /novels/{id}` | 读元数据；改书名；删除 |
| `GET/POST /novels/{id}/volumes` | 卷列表；新建一卷（`{premise, name?, mode?}`），返回 `{id, change_id, question, job}` |
| `GET/PUT/DELETE /novels/{id}/volumes/{volume_id}` | 卷纲页的全部；改卷名、本卷梗概、完结条件；删一卷 |
| `GET .../volumes/{volume}/cards` | 这一卷的故事卡 |
| `GET /novels/{id}/shelf` | 书下那一列：卷（带它的卡）和不属于任何卷的故事卡，按故事的先后 |
| `POST /novels/{id}/cards` | 新建故事卡（`{body, volume_id?, before_id?}`，不给卷就不属于任何卷），返回 `{id, change_id}`；单张卡的接口都是 `/novels/{id}/cards/{card_id}/…` |
| `GET/PUT/DELETE .../cards/{card_id}` | 读、写、删一张卡（删卡连带删它下面的章，不能撤销；读带 `target_words`、`chapter_plan`） |
| `POST .../cards/{card_id}/seen` | 把这张卡现在所有写完的章记为看过 |
| `GET .../cards/{card_id}/chapters` | 这张卡下全部章（带 `id`、顺序、`partial`、作者） |
| `PUT .../cards/{card_id}/chapters/{chapter_id}` | 手改一章（没写完的章不能改） |
| `DELETE .../cards/{card_id}/chapters/{chapter_id}` | 删一章，直接删、不能撤销；这张卡正在写章时 400 |

**api/world.py**（都在 `/novels/{id}/world` 下；写接口都返回 `change_id`，撤销靠它；页面数据的样子见 `api/world_shapes.py`）

| 方法与路径 | 说明 |
|---|---|
| `GET ""` | 世界观页要的全部：种类、设定、人物、力量体系、AI 对力量体系提的改动 |
| `PUT /tags` | 流派、力量的路数、基调三格 |
| `POST /kinds`、`PUT/DELETE /kinds/{id}` | 种类；删种类连里面的设定一起删 |
| `POST /entries`、`PUT/DELETE /entries/{id}`、`PUT .../spare`、`POST .../move` | 设定；收进备用；换先后 |
| `POST /people`、`PUT/DELETE /people/{id}` | 人物；带 `items` 就是能力、状态、资源整组换 |
| `POST /relations`、`PUT/DELETE /relations/{id}` | 两个人物的关系 |
| `GET /changes?target=`、`POST /changes`、`PUT/DELETE /changes/{id}` | 从哪一章起变成什么样 |
| `POST /decide` | 确认或忽略 AI 写的（`{verb, refs}`），能一次好几样 |
| `PUT /systems`、`DELETE /systems/{id}` | 一套力量体系 |

**api/settings.py**（改动都返回改完以后的整份设置；返回里没有密钥）

| 方法与路径 | 说明 |
|---|---|
| `GET /settings` | 服务商、默认模型、六项任务用的模型、自动压缩、技巧检索有没有启用 |
| `PUT/DELETE /settings/providers/{provider}` | 联网验证密钥后存下（`{key, base_url}`）；移除 |
| `GET/PUT/DELETE /settings/providers/{provider}/models` | 联网问有哪些模型；加一个模型或改它的上下文长度（`{name, context}`）；移除（`?name=`） |
| `PUT /settings/providers/{provider}/favorites` | 收藏或取消（`{name, on}`） |
| `PUT /settings/default`、`PUT /settings/tasks/{task}` | 选模型（`{provider, model}`，任务另有 `effort`）；都空是取消 |
| `PUT /settings/compact-at` | 自动压缩对话（`{value}`：20／40／60／70／80／90、`"off"`、null 是跟着模型走） |

**api/meta.py**

| 方法与路径 | 说明 |
|---|---|
| `GET /novels/{id}/overview` | 总览：进度、最近改动、用量、下一步确认卡 |
| `POST /novels/{id}/changes/{change_id}/undo`、`.../redo` | 撤销一次改动、恢复撤销过的；返回 `{done, lost, kept}`，`done` 为假时什么都没动，确认后带 `{confirm: true}` 再来 |

**api/stream.py**（流式接口返回 SSE）

| 方法与路径 | 说明 |
|---|---|
| `POST /novels/{id}/cards/{card_id}/chapters/write` | 流式写章：`{mode: new\|continue\|rewrite, chapter_id?, idea}`；continue、rewrite 要带 `chapter_id` |
| `POST .../chapters/stop` | 停止这张卡正在写的章 |
| `POST /novels/{id}/chat/{session_id}` | 聊天发话：`{page_scope, text, quote?, modifier?, notes?, retry?}`，SSE 事件流；page_scope 是作者此刻的页面：`world`、`volume:<卷id>` 或 `card:<卡id>` |
| `POST /novels/{id}/chat/{session_id}/answer` | 回答聊天里等着的问题卡或确认卡 |
| `GET /novels/{id}/chat/{session_id}` | 读聊天历史 |
| `POST /novels/{id}/chat/{session_id}/compact` | 现在就把较早的对话压缩成摘要 |

## 聊天 agent

全书一份系统提示词、一套工具（`chat/tools.py`、`chat/work_tools.py`），换页只换随作者那句话带去的材料（`chat/page.py`）。ref 用 `类型:id`（见上）。ref 格式不对或库里找不到时，工具把原因回给模型，提示从上下文括号里原样复制 ref 重试。聊天不能删除任何东西。推演、分章、写章、展开梗概、写卷纲、升级为卷都在后台做，做完程序在对话里留交代。事件见 `chat/agent.py` 开头的说明。

## 前端的 id 约定

界面不显示任何 id。`js/nodes.js` 管各处路由，`hideRefs` 把后端改动说明里的 ref 换成对象种类的名称；聊天事件和确认卡只给卡 id，而卡页路由要卷 id，由 `js/cardVolume.js` 的 `findCardVolume` 查（扫各卷的卡并缓存）。

## 已知限制

- RAG 下一轮做；全书章号下一轮做。
- 没有删卷。
- DeepSeek 流式调用的 token 用量没有验证过。
