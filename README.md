# 网文自动生成平台（MVP）

每本小说只有书名、一段自由文本的"设定"、一段"主要人物"文本、剧情事实和章节；按这些逐章生成中文网文。个人自用，每本小说一个独立目录。

## 生成一章

每一章都由你审阅后决定，系统只提醒、不替你做主：

1. 点“生成下一章”：模型写出草稿；若已有“已确认”的事实，再逐条核对草稿有没有“吃书”（没有已确认事实时不调用检查模型）。然后暂停，**什么都不保存**。
2. 审阅区显示草稿、核对提醒（冲突并排显示：被违背的事实原文 vs 本章里的原文；检查可能误判，**冲突不会阻止保存**）和本章的新事实（默认都不勾选）。
3. 你决定：
   - **同意并保存**：存章，勾选的新事实成为“已确认”，其余存为“未确认”；
   - **按意见重新写**：写下修改意见，模型在上一版草稿的基础上重写并重新核对，可以反复；
   - **放弃**：不存，结束这次生成。

等待审阅的章保存在小说目录的断点库里，刷新页面、重启服务后仍在。同一时间一本小说只能有一章在审阅。重新写时若模型报错，这份草稿就丢了，需要重新生成。

接口：`POST /api/novels/{id}/chapters/generate`（`{"instruction": ""}`）、`GET .../chapters/pending`、`POST .../chapters/review`（`{"action": "approve", "accepted": [0]}` / `{"action": "revise", "feedback": "..."}` / `{"action": "discard"}`）。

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
