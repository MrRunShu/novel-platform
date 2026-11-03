# 网文自动生成平台（MVP）

每本小说由书名、设定文件（总纲、主角卡、反派设计、主要角色、世界观、力量体系）和章节组成；按这些设定逐章生成中文网文。个人自用，每本小说一个独立目录，里面是 `novel.json`、`设定/*.md`、`正文/*.md`。

## 生成一章

每一章都由你审阅后决定：

1. 点“生成下一章”：模型读设定写出草稿，然后暂停，**什么都不保存**。
2. 审阅区显示草稿。
3. 你决定：
   - **同意并保存**：存为下一章；
   - **按意见重新写**：写下修改意见，模型在上一版草稿的基础上重写，可以反复；
   - **放弃**：不存，结束这次生成。

等待审阅的章保存在小说目录的断点库里，刷新页面、重启服务后仍在。同一时间一本小说只能有一章在审阅。重新写时若模型报错，这份草稿就丢了，需要重新生成。

其他接口：`GET /api/novels/{id}`（返回 `{title, chapters}`）、`GET /api/novels/{id}/docs`（读各份设定）、`PUT /api/novels/{id}/docs/{name}`（请求体 `{"body": "…"}`，写一份设定）。

接口：`POST /api/novels/{id}/chapters/generate`（`{"instruction": ""}`）、`GET .../chapters/pending`、`POST .../chapters/review`（`{"action": "approve"}` / `{"action": "revise", "feedback": "..."}` / `{"action": "discard"}`）。

## 世界观补完

按 `prompts/worldbuild_guide.json` 的步骤一站一站走：问询（详细模式）或直接起草（快速模式），每站起草设定稿后让作者审阅，同意才写进设定文件；走完后通读一遍给出问题清单，作者确认才结束。

接口：`POST /api/novels/{id}/worldbuild/start`（`{"mode": "detailed"|"quick", "idea": "...", "step": 可选，从指定步骤开始}`）、`GET .../worldbuild/pending`、`POST .../worldbuild/reply`。同一时间一本小说只能有一次补完在进行；走完返回 `{"done": true}`。

每次暂停带一个 `kind`，只接受该种类允许的回复动作：

| kind | 动作 | 请求体 | 含义 |
|---|---|---|---|
| question | `answer` | `{"action": "answer", "answers": {题目id: {"choices": [label], "text": "..."}}}` | 回答问题卡（全空当作跳过） |
| question | `skip` | `{"action": "skip"}` | 跳过这张卡 |
| question | `rest_auto` | `{"action": "rest_auto"}` | 剩下的步骤改成快速模式 |
| question | `back` | `{"action": "back"}` | 回上一步的审阅（第一步不可用） |
| question | `back_round` | `{"action": "back_round"}` | 回到本站上一轮问询（已是最早一轮则不可用） |
| step_review | `approve` | `{"action": "approve"}` | 同意本站稿子，写入设定文件 |
| step_review | `object` | `{"action": "object", "feedback": "..."}` | 提反对意见，按意见重写 |
| step_review | `back_round` | `{"action": "back_round"}` | 回到本站最后答的那一轮问询，答案预填 |
| question / step_review / final | `goto` | `{"action": "goto", "step": 步骤id}` | 跳到已定稿的站，进入可编辑页（step_edit） |
| step_edit | `save` | `{"action": "save", "docs": {文件名: 全文}}` | 保存；文件必须正好是本站那几份 |
| step_edit | `cancel` | `{"action": "cancel"}` | 放弃编辑，回到跳走之前的暂停 |
| final | `confirm` | `{"action": "confirm"}` | 确认，结束补完 |
| final | `redo` | `{"action": "redo", "step": 步骤id}` | 从该步的固定问题卡重来，其他步骤的文件保留 |
| error | `retry` | `{"action": "retry"}` | 模型出错后重试 |

往回改不会删掉后面的设定文件。编辑保存后继续往下走时，已走过的站默认只审阅磁盘上已有的稿子，不重写；走到原来进行中的那一站才恢复正常流程。

术语见 [CONTEXT.md](CONTEXT.md)，架构见 [docs/architecture.md](docs/architecture.md)。

## 运行

```bash
pip install -e ".[dev]"
cp .env.example .env        # 填入 DEEPSEEK_API_KEY
uvicorn --factory novel_platform.app:create_app
```

打开 http://127.0.0.1:8000 。必须用 `-e`（可编辑安装）：前端文件按源码目录的相对位置找，装进 site-packages 后找不到。

环境变量（写在 `.env`，也可直接设）：`DEEPSEEK_API_KEY`（必填，调用模型时才检查）、`DEEPSEEK_MODEL`（默认 `deepseek-chat`）、`DATA_DIR`（小说目录，默认 `data/novels`，相对启动时的工作目录）。

## 测试

```bash
pytest
```

测试全部使用假模型，不需要 key、不花钱。
