# 网文自动生成平台

AI 辅助的中文网文写作工具，个人自用。每本小说一个独立目录和一个 SQLite 库：书名、世界观（各类设定、人物、力量体系，和它们从哪一章起变成什么样）、分卷的卷纲和故事卡、故事卡下的章。围绕一张张故事卡，一章一章流式生成；也可以在页面里和 AI 聊，让它改内容、加设定，聊世界观、聊整卷、聊故事卡都是直接聊。

## 运行

```bash
pip install -e ".[dev]"
cp .env.example .env        # 可以不改
uvicorn --factory novel_platform.app:create_app
```

打开 http://127.0.0.1:8000 ，在左边的「设置」里选服务商、填 API 密钥、选模型，填完立刻能用。密钥存在系统的钥匙串里（Windows 是凭据管理器），不写进任何文件。连上 Google Gemini 才有写作技巧检索，建索引和每次检索都会调用它的向量接口；没连，其余照常。必须用 `-e`（可编辑安装）：前端文件按源码目录的相对位置找，装进 site-packages 后找不到。

前端是 `frontend/` 下的 Vue 3，不用打包、没有 npm：依赖（vue、vue-router、marked、dompurify）和字体经 CDN 加载（见 `frontend/index.html` 的 import map），所以**首次打开需要联网**。

环境变量（写在 `.env`，也可直接设）：

| 变量 | 含义 |
|---|---|
| `SKILLS_DIR` | 可选。写作技巧库的文件夹，默认是源码里的 `prompts/skills`；向量索引缓存 `.index.npz` 也存在这里面 |
| `DATA_DIR` | 可选。「设置 → 存储」里换过就用换的那个；没换过用它，也没写就用 `data/novels`（相对启动时的工作目录） |
| `SETTINGS_DIR` | 可选。设置放的文件夹，默认在系统的用户目录下（Windows 是 `%LOCALAPPDATA%\novel-platform`） |

## 目录结构

```
src/novel_platform/
  app.py            应用工厂（入口 novel_platform.app:create_app）、异常到状态码的映射、挂载 frontend/
  service.py        把各部分装到一起：删书删卡删卷删章、接着断了的活、撤销
  inbox.py          待处理：等作者动手的每一件，页面和聊天看同一份、用同一种回答
  relay.py          「交给 AI」：推演 → 分章 → 写正文，一件做完接下一件
  jobs.py、feed.py、stopping.py  后台活（占位、停止、等作者回答、中断了接着做）、一本书的事件流、停止信号
  overview.py       总览页和书架要的聚合数据（只读）
  next_step.py      下一步该做什么：用规则算，不调模型
  config.py         读 .env 与环境变量
  errors.py         自定义异常；各对应哪个状态码在 app.py
  api/              HTTP 路由，只做入口字段校验和转交
    books.py          书架、故事卡、章、导出全书
    volumes.py        卷：看、建、改、删，升级和撤销升级
    route.py、stages.py、chapter_plans.py  剧情路线图的步；阶段卡；开始分章
    deduce.py         推演：现状、替他填开推卡、改走向、建卡前的点子
    inbox.py          待处理和下一步。开推、回答、采纳、接着做都从 POST inbox/{编号}/act 进来；opening_asks.py 是开书那几张卡另带的内容
    world.py、lines.py  世界观页；线库（故事线、伏笔、待确认的线）。world_shapes.py 把页面的叫法和存储的格子互换
    opening.py        模板库、蓝本（用模板、融合、我的要求）、开书；opening_shapes.py 是数据的样子
    reading.py        正文目录、一章的正文、写这一章带了什么
    jobs.py           开始写章、停止，后台活的现状和事件流（SSE）
    stream.py、chat_sessions.py  聊天的发话、回答、历史、退回、分叉；对话列表
    meta.py、settings.py  总览、撤销、看发给模型的内容；服务商、模型分配、自动压缩
    telling.py        改了书就在事件流里说一声，别的窗口听到就重读
    test_input.py     测试用补充输入的路由，只在 NOVEL_TEST_INPUTS=1 时挂载
    common.py         各路由文件共用的小件
  chat/             聊天
    agent.py          聊天 agent 与 ChatManager；loop.py 一轮里调模型、跑工具
    tools.py、work_tools.py  聊天 agent 的工具：读改内容、存设定、卷纲、阶段卡、故事线，问作者；让 AI 在后台干活
    page.py           作者在哪一页（world / lines / volume:<卷id> / card:<卡id>），带哪些材料
    todo.py           正有事在问他时，这句话先由程序过一遍；reports.py 大活做完的交代
  llm/              模型与提示词
    client.py         所有角色共用的一次模型调用 ask()，调用失败的说法
    providers.py      服务商表和四种接口：建模型、列模型
    models.py         六项任务各用哪个模型、容量、压缩点
    skill_search.py   技巧检索的向量接口，跟着 Google 的密钥走
    parsing.py        解析模型回复
    context.py        把设定、卷纲、故事卡整理成给模型的文本（纯函数）
    usage.py          token 用量记录（模型回调）
    trace.py          记下发给模型什么；AI_ROUTES 是哪些请求算 AI 动手的唯一名单
    test_input.py     测试用补充输入：按角色名存补充文字、干跑开关（只在内存里，见下文）
  asking/           向作者问清几件事：问到了哪几格、下一步问什么，由程序记着
  world/            新开书：模板、特化、主角、融合
  deduce/           推演：一步一步推出一张故事卡的剧情（先看 __init__.py 里的分工）
  skills/           写作技巧库：读文件、向量索引、检索
  writing/          写章
    write_chapter.py  写章的活：一章章写，停和接着做
    draft.py          写出一章的正文：重对停在哪、想、流式写、落笔
    bundle.py         写章材料 Material：想、写、改能看到什么只在这里挑
    facts.py          写到这一章为止定下的事，给检查和更新用（看得到秘密和状态）
    check.py          找一章的毛病：能数的程序数，别的问审核模型；不让改稿的人看到秘密
    revise.py         照毛病只改那几段：搜技巧、守住作者写过的段落和字数
    polish.py         查和改的循环：每章两轮，审核三轮；改不好的进问题表
    review.py         审一段、审整张卡看什么，回复怎么读，和整张卡的收尾（伏笔、升档）
    reviewing.py      审核这件活：什么时候起、停、接着审，照作者一句话改一条意见；不占着卡
    review_record.py  审过的每一次给页面看的样子
    route_ideas.py    审核提议改图的四种：怎么读、怎么存、采纳以后怎么落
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
    step_text.py      路线图上的步、阶段卡写成给模型看的话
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
    mdsections.py     卡纲分节文字的纯函数；checks.py 共用的格子校验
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
    lines.py、seeds.py  故事线（点就是路线图的步）、伏笔
    volumes.py        卷纲的十一格和读者盼着的大事
    pending.py        待确认项（线、设定）的采纳与拒绝
    proposals.py      一章名下待确认的：列出来，重写、删掉时清理
    deduction.py      推演记录，和开推前要定的起点、终点、节奏
    transcript.py、chat_sessions.py  聊天的会话文件；对话的名字等
    requests.py       从会话和轨迹文件里读出每一次模型调用
    state.py          上次打开、用量.jsonl、轨迹/
  prompts/          提示词和指导文件
    *.md                   各角色的提示词（分章、写章、查和改、聊天、写作技巧）；writing_style.md 是文风
    ai_words.json          AI 爱用的套话，各自一章最多几次
    worlds/*.json          自带的世界模板；world_groups.json 是模板的大类
    skills/                写作技巧库，不上传（.gitignore）
frontend/
  index.html        入口，含 import map
  css/              ui/ 公用的样式和变量，app/ 外壳，其余一页一个文件夹
  js/
    main.js、api.js  启动、发请求
    app/            外壳：路由、侧栏和确认框、右边的聊天栏（desk.js 管摆在作者面前的是哪几件、下一步怎么走）、每页一个 *View（把取数层接到页面上）
    book/           取数层：打开着的一本书、事件流、对话（chat.js）、待处理（inbox.js）、后端叫法换成页面叫法、页面动作对应哪个接口
    shell/ ui/ route/ settings/ labels/   侧栏、公用小件、剧情路线图、设置窗口、界面文字
    review/         审核：故事卡页和聊天栏共用的一条意见、聊天里的结果卡，和「第几轮、正在干什么」的说法
    *page/ chatpanel/ worldtemplates/     各页的组件：只管长相和交互，不发请求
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

干跑（只返回将要发给模型的完整提示词，不调模型）：`PUT /api/test-input-dry-run`，请求体 `{"on": true}`；关掉用 `{"on": false}`。开着时，当场等结果的接口（如 `POST .../push/aims`、`POST .../card-ideas`）返回 200 和 `{"dry_run": true, "system": "...", "user": "..."}`。

写章、分章的角色（名单是 `llm/test_input.py` 的 `NO_DRY_RUN_ROLES`）不参与干跑：补充文字照样拼进去，但模型照常调用。因为它们在后台跑，中途停下没有请求可以回，还会留下做了一半的东西；想看写章的提示词，写完用 `GET .../requests?chapter=<章id>` 看真发出去的那份。

数据只在进程内存里，不写库、不写书的目录，重启即清。聊天 agent 不走这条路（它直接调模型），贴了也不生效。

## 页面检查

```bash
python -m pytest tests/test_ui_app.py
```

在无头浏览器里把真页面接着假模型走一遍，再把每页量一遍：有没有切字、出框、重叠。大约 1 到 2 分钟；取不到 vue（断网）时标成跳过。

## 数据目录

放书的文件夹（默认 `data/novels`，见上面的 `DATA_DIR`）下每本小说一个目录 `<id>/`，id 是 32 位小写十六进制：

```
book.db                             SQLite（SQLAlchemy ORM），作品内容都在这里：
                                      books（书名、创建时间、流派和基调、力量体系）
                                      volumes、volume_cells（卷纲的格子）、cards（含卡纲、起点、终点、来源、采纳没有）
                                      stages、steps（剧情路线图）、lines（故事线）、seeds（伏笔）
                                      chapters（章名、章纲、所属卡、顺序、planned/partial/done、来源）
                                      kinds（种类）、entries（设定）、entry_rules（小规则）
                                      characters（人物）、person_items（能力、状态、资源、关系）、setting_changes（变化）
                                      author_marks（每段是 ai 还是 user 写的）
                                      jobs、deductions、chapter_plans、reworks（后台活、推演、分章方案、改好等他定的正文）
                                      changes、change_log（每次改动和它改的每一格，撤销靠它）
                                      schema_info（结构版本号，升级步在 storage/upgrades.py）
chapters/<章id>.md                  章正文，第一行是 “# 标题”
会话/<会话id>.jsonl                  聊天记录，一个会话一个文件，一行一条
轨迹/                               单独的活发给模型的全部内容，和排查记录
用量.jsonl                           每次模型调用的 token 数，带“块”名
```

卷、故事卡、章、设定、人物各有 12 位小写字母数字的随机 id（`storage/ids.py` 的 `ID_LEN`），全书唯一、不变；界面不显示，网址和引用里用。“第 N 卷”“第 N 章”是顺序算出来的，不存。引用统一写成 `类型:id`：`entry:`、`person:`、`system:`、`volume:`、`card:`、`stage:`、`step:`、`chapter:`、`line:`（拼法在 `storage/ids.py`，读写内容的几种在 `storage/refs.py`）。

旧版软件的书（`book.db` 版本低于 31）不搬过来：书架上列出来、写明原因，点不开，文件夹里什么都不动。

## 测试与格式化

```bash
python -m pytest
ruff format
```

测试全部使用假模型，不需要 key、不花钱。`tests/test_ui_*.py` 在无头浏览器里点真页面和各页组件，要能取到 vue；`tests/js/` 是前端纯函数的测试，用 node 跑。

## API 概览

都在 `/api` 下，一条条的参数看各路由文件，文件怎么分见上面的目录结构。`{id}` 是小说 id（32 位十六进制），别的 id 是 12 位。错误体是 `{error: 异常类名, detail: 给作者看的话}`。几条通用的规矩：

- **作者改了书的接口**多半返回 `change_id`，撤销用 `POST /novels/{id}/changes/{change_id}/undo`；返回 `{done, lost, kept}`，`done` 为假是什么都没动，给作者看过清单再带 `{confirm: true}` 来一次。删卷、删卡、删章不能撤。
- **让 AI 干活的接口**马上返回 `{job}`，活在后台做；先 `GET /novels/{id}/jobs` 拿现状和 `cursor`，再听 `GET /novels/{id}/events?after=<cursor>`。停止是 `POST .../jobs/{job_id}/stop`。
- **等作者定的事**都在 `GET /novels/{id}/inbox`，回答都用 `POST .../inbox/{编号}/act`（`{key, text?, reason?, picks?}`）：开推、选走向、采纳故事卡和分章方案、收下新设定、处理问题、从中断处继续。`GET .../next` 说下一步该做什么。
- **聊天**：`POST /novels/{id}/chat/{session_id}`，体是 `{page_scope, text, quote?, modifier?, notes?, retry?}`，返回 SSE；`page_scope` 是作者此刻的页面：`world`、`lines`、`volume:<卷id>` 或 `card:<卡id>`。

## 聊天 agent

全书一份系统提示词、一套工具（`chat/tools.py`、`chat/work_tools.py`），换页只换随作者那句话带去的材料（`chat/page.py`）。ref 用 `类型:id`（见上）。ref 格式不对或库里找不到时，工具把原因回给模型，提示从上下文括号里原样复制 ref 重试。聊天不能删除任何东西。推演、分章、写章、展开梗概、写卷纲、升级为卷都在后台做，做完程序在对话里留交代。事件见 `chat/agent.py` 开头的说明。

## 前端的 id 约定

界面不显示任何 id。页面之间跳转用引用（`card:<id>`、`chapter:<id>`、`step:<id>`……），怎么去都在 `js/app/bookContext.js` 的 `useGoTo`；只知道步、阶段在哪、不知道是哪张卡时，问 `GET /novels/{id}/card-of/{引用}`。

## 已知限制

- 全部功能只用假模型测过，提示词在真模型上的效果没有验证。
- DeepSeek 关着「思考」：带工具的对话要把思考内容发回去，现用的库不会发。
- 没有连 Google Gemini 就没有写作技巧检索。
