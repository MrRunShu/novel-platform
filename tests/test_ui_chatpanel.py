"""聊天栏（frontend/js/chatpanel）：用无头浏览器打开 tests/ui_gallery_chatpanel，1600 和 1280 两种窗口宽各跑一遍。

开页面、抓报错、量出框的办法和界面底座共用（ui_kit.py）。
设了环境变量 UI_GALLERY_SHOTS=<文件夹> 就把各种情况的截图存进去。
"""

import json
import re

import pytest
import ui_kit

sync_api = pytest.importorskip("playwright.sync_api")

PAGE = "/tests/ui_gallery_chatpanel/"
OPEN_BUDGET_MS = 1000  # 500 条的对话从换过去到画出来（实测约 100）
FRAME_BUDGET_MS = 50  # 500 条时逐字出现、滚动，平均一帧（实测约 17）


show = ui_kit.show_cases(PAGE)


def calls(g, what: str) -> list:
    """演示页记下的某一种动作的内容（只留最近 6 条，所以每一步做完就看）。"""
    lines = [line for line in g.log().splitlines() if line.startswith(what + " ")]
    return [json.loads(line[len(what) + 1 :]) for line in lines]


def gap(box) -> float:
    return box.evaluate("(b) => b.scrollHeight - b.scrollTop - b.clientHeight")


def top_after_layout(box) -> float:
    return box.evaluate(
        "(b) => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(b.scrollTop))))"
    )


def key(locator, **event) -> None:
    locator.evaluate(
        "(el, e) => el.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...e }))", event
    )


def test_every_case_draws_without_overflow_or_overlap(show):
    g, _ = show()
    assert g.page.locator("[data-case] .ch").count() == g.page.evaluate("Object.keys(__cases).length") > 20
    # 没画到的行高度是估的、长卡的按钮盖在正文上面，都会被量成重叠：先全部画出来、长卡滚到底
    g.page.add_style_tag(content=".ch-row { content-visibility: visible !important }")
    g.page.evaluate("document.querySelectorAll('.ch-leaf').forEach((e) => (e.scrollTop = e.scrollHeight))")
    g.page.wait_for_timeout(300)
    assert g.scan() == []
    for name in ("long", "talk", "stage", "stagenext", "addturn", "ideas", "turning", "rethinking", "story", "wide"):
        g.shot(name, g.page.locator(f"[data-case='{name}'] .ch"))


def test_nothing_sticks_out_of_the_panel(show):
    g, _ = show()
    out = g.page.evaluate(
        """() => [...document.querySelectorAll('.ch')].flatMap((panel) => {
          const p = panel.getBoundingClientRect();
          return [...panel.querySelectorAll('button, input, textarea, .ch-row, .ch-leaf')]
            .filter((e) => { const r = e.getBoundingClientRect(); return r.width && (r.left < p.left - 1 || r.right > p.right + 1); })
            .map((e) => panel.closest('[data-case]').dataset.case + ' ' + e.className);
        })"""
    )
    assert out == []


# ---- 说话 ----


def test_reply_streams_while_author_keeps_typing(show):
    g, area = show("empty")
    page, ta = g.page, area.locator(".ch-ta")
    ta.fill("惠惠怎么样")
    ta.press("Enter")
    assert ta.input_value() == ""
    page.wait_for_function("__cases.empty.rows.at(-1)?.streaming")
    lengths = set()
    for _ in range(8):
        lengths.add(len(area.locator(".ch-a").inner_text() if area.locator(".ch-a").count() else ""))
        page.wait_for_timeout(90)
    assert len(lengths) >= 4, f"不是逐字出来的：{lengths}"
    # 还在回复：能打字，回车不发，字不丢，旁边说明
    ta.press_sequentially("我接着说")
    ta.press("Enter")
    assert ta.input_value() == "我接着说"
    assert area.locator(".ch-hint-text").inner_text() == "AI 回复结束后可发送"
    page.wait_for_function("!__cases.empty.reply", timeout=8000)
    assert calls(g, "send") == ["惠惠怎么样"]
    # 说完按 Markdown 画好了
    area.locator(".ch-md li").nth(1).wait_for()
    assert "**" not in area.locator(".ch-a").inner_text()
    ta.press("Enter")
    page.wait_for_function("__cases.empty.rows.filter((r) => r.kind === 'author').length === 2")


def test_stop_ignores_the_second_click_of_a_double_send(show):
    g, area = show("empty")
    area.locator(".ch-ta").fill("惠惠怎么样")
    area.get_by_label("发送").click()
    stop = area.get_by_label("停止回复")
    stop.click()  # 停止钮刚出现在发送钮的位置上
    assert "stop-reply" not in g.log()
    g.page.wait_for_timeout(650)
    stop.click()
    assert "stop-reply" in g.log()


def test_input_method_enter_newline_and_growth(show):
    g, area = show("empty")
    ta = area.locator(".ch-ta")
    ta.fill("惠")
    key(ta, key="Enter", isComposing=True)
    key(ta, key="Enter", keyCode=229)
    assert ta.input_value() == "惠" and calls(g, "send") == []
    one = ta.bounding_box()["height"]
    for _ in range(3):
        ta.press("Shift+Enter")
    assert ta.input_value() == "惠\n\n\n"
    assert ta.bounding_box()["height"] > one * 2.5
    ta.fill("行\n" * 40)
    tall = ta.bounding_box()["height"]
    assert one * 5.5 < tall < one * 7, "最多长到 8 行"
    ta.fill("字" * 4010)
    assert area.locator(".ch-hint-text").inner_text() == "超出 10 字，请删减后发送"
    assert area.get_by_label("发送").is_disabled()


def test_rejected_message_comes_back_with_the_reason(show):
    _, area = show("empty")
    ta = area.locator(".ch-ta")
    ta.fill("这句会失败")
    ta.press("Enter")
    ta.press_sequentially("新打的")
    area.locator(".ch-in .ch-fail").wait_for()
    assert "没有响应" in area.locator(".ch-in .ch-fail").inner_text()
    assert ta.input_value() == "这句会失败\n新打的"
    assert area.locator(".ch-u").count() == 0


# ---- 滚动 ----


def test_follows_the_end_but_never_pulls_the_author_back(show):
    g, area = show("thread")
    page, box = g.page, area.locator(".ch-box")
    page.wait_for_timeout(300)
    assert gap(box) < 2 and area.locator(".ch-toend").count() == 0
    page.evaluate("window.__stream = __cases.thread.stream('很长的一段回复，一直往下长。\\n\\n'.repeat(40), 4); 0")
    page.wait_for_function("__cases.thread.rows.at(-1).text?.length > 120")
    assert gap(box) < 40, "新的字出来时没有跟到底"
    # 往上翻一点点就停住，后面再长也不动
    box.hover()
    page.mouse.wheel(0, -120)
    area.locator(".ch-toend").wait_for()
    page.wait_for_timeout(150)
    stay = top_after_layout(box)
    before = page.evaluate("__cases.thread.rows.at(-1).text.length")
    page.wait_for_timeout(500)
    assert page.evaluate("__cases.thread.rows.at(-1).text.length") > before + 30
    assert abs(top_after_layout(box) - stay) < 2, "作者往上翻了还被拽下来"
    area.locator(".ch-toend").click()
    assert gap(box) < 40
    page.wait_for_function("!__cases.thread.reply", timeout=15000)
    page.wait_for_timeout(200)
    assert gap(box) < 2
    # 翻上去以后自己说话：回到最新
    page.mouse.wheel(0, -900)
    area.locator(".ch-toend").wait_for()
    area.locator(".ch-ta").fill("我说一句")
    area.locator(".ch-ta").press("Enter")
    area.locator(".ch-toend").wait_for(state="detached")
    page.wait_for_timeout(200)
    assert gap(box) < 40


def test_opening_a_report_section_does_not_jump_to_the_end(show):
    g, area = show("auto")
    more = area.locator(".ch-sec__more").first
    area.locator(".ch-rp__head").scroll_into_view_if_needed()
    g.page.wait_for_timeout(300)  # 离底很近，先让它贴到最新
    y = area.locator(".ch-sec__label", has_text="AI 代选").bounding_box()["y"]
    more.click()
    g.page.wait_for_timeout(200)
    assert area.locator(".ch-sec").nth(1).locator(".ch-sec__row").count() == 14
    assert abs(area.locator(".ch-sec__label", has_text="AI 代选").bounding_box()["y"] - y) < 3


def test_card_that_pops_up_does_not_hide_the_latest_line(show):
    g, area = show("thread")
    g.page.evaluate("import('./fixtures.js').then((f) => (__cases.thread.cards = [f.question]))")
    area.locator(".ch-leaf").wait_for()
    g.page.wait_for_timeout(400)
    assert gap(area.locator(".ch-box")) < 2


def test_500_messages_stay_fast(show):
    g, area = show("empty")
    got = g.page.evaluate(
        """async () => {
          const raf = () => new Promise((r) => requestAnimationFrame(r)), c = __cases.empty, box = document.querySelector('.ch-box');
          const rows = __longThread(500);
          const t = performance.now();
          c.sessionId = 'a'; c.rows = rows;
          await raf(); await raf();
          const open = performance.now() - t;
          const frames = async (work) => { const list = []; let last = performance.now(), on = true;
            const tick = (now) => { list.push(now - last); last = now; on && requestAnimationFrame(tick); }; requestAnimationFrame(tick);
            await work(); on = false; return list.reduce((a, b) => a + b, 0) / list.length; };
          const stream = await frames(() => c.stream('这一步可以这样改：**先让他赚到钱**，再赔光。'.repeat(8), 4));
          const scroll = await frames(async () => { for (let i = 0; i < 40; i++) { box.scrollTop -= 600; await raf(); } });
          return { open, stream, scroll };
        }"""
    )
    assert area.locator(".ch-row").count() == 501
    assert got["open"] < OPEN_BUDGET_MS and got["stream"] < FRAME_BUDGET_MS and got["scroll"] < FRAME_BUDGET_MS, got


# ---- 等你动手的卡 ----


def test_question_option_can_only_be_answered_once(show):
    g, area = show("choose")
    area.locator(".ch-opt").nth(1).dblclick()
    assert area.locator(".ch-opt").nth(0).is_disabled()
    area.locator(".ch-leaf").wait_for(state="detached")
    assert calls(g, "card") == [{"id": "q3", "key": "b"}]
    assert area.locator(".ch-n__answer").last.inner_text() == "一个人逃回镇上"


def test_question_own_answer_survives_folding_and_failure(show):
    g, area = show("choose")
    area.locator(".ch-opt", has_text="自行填写").click()
    own = area.locator(".ch-fill input")
    assert own.evaluate("(e) => e === document.activeElement")
    assert area.get_by_role("button", name="提交").is_disabled()
    own.fill("先失败一次")
    key(own, key="Enter", isComposing=True)
    assert calls(g, "card") == []
    # 没理它、直接说话：收成一行，不消失；展开以后打的字还在
    area.locator(".ch-ta").fill("先不说这个")
    area.locator(".ch-ta").press("Enter")
    area.locator(".ch-slip").click()
    assert own.input_value() == "先失败一次"
    own.press("Enter")
    area.locator(".ch-leaf .ch-fail").wait_for()
    assert own.input_value() == "先失败一次" and own.is_enabled()
    own.fill("让阿克娅自己爬出来")
    own.press("Enter")
    area.locator(".ch-leaf").wait_for(state="detached")
    assert calls(g, "card")[-1] == {"id": "q3", "key": "own", "text": "让阿克娅自己爬出来"}


# ---- AI 起草、等他定的三种卡 ----


def test_a_stage_card_is_changed_in_place_and_only_what_changed_is_sent(show):
    g, area = show("stage")
    leaf = area.locator(".ch-leaf")
    assert leaf.get_by_label("阶段目标").input_value() == "有口饭吃，弄清系统怎么给点"
    assert leaf.get_by_role("button", name="结束这张故事卡").count() == 0  # 头一张还没有什么可结束的
    leaf.get_by_label("阶段目标").fill("把护罩修好")
    leaf.get_by_label("结尾").fill("营地保不住了")
    leaf.get_by_text("舒缓", exact=True).click()
    assert leaf.get_by_label("转折点").count() == 0  # 舒缓的不设转折点
    leaf.get_by_role("button", name="确定").click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1]["body"] == {"goal": "把护罩修好", "pace": "舒缓", "ending": "营地保不住了"}


def test_turning_points_can_be_swapped_dropped_and_written(show):
    g, area = show("stage")
    leaf = area.locator(".ch-leaf")
    leaf.get_by_role("button", name="换一个").click()
    leaf.get_by_role("button", name="换一个").and_(leaf.locator(":enabled")).wait_for()
    assert calls(g, "card")[-1] == {"id": "idea:s1", "key": "turn", "text": "", "body": {}}
    leaf.get_by_role("button", name="删除").click()
    leaf.get_by_text("本阶段不设转折点").wait_for()
    leaf.get_by_role("button", name="自己写").click()
    leaf.get_by_label("转折点").fill("护罩提前碎了")
    leaf.get_by_role("button", name="确定").click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1]["body"] == {"turns": [{"text": "护罩提前碎了", "chapter_id": None}]}


def test_things_from_the_book_are_picked_from_a_list_that_scrolls_and_searches(show):
    g, area = show("stage")
    leaf, page = area.locator(".ch-leaf"), g.page
    leaf.get_by_role("button", name="＋ 添加").click()
    box = page.locator(".ui-refs")
    box.locator(".ui-refs__item").first.wait_for()
    assert box.locator(".ui-refs__head").all_inner_texts() == ["伏笔", "人物", "势力", "写过的事"]
    scroller = box.locator(".ui-refs__list")
    assert scroller.evaluate("(e) => e.scrollHeight > e.clientHeight && e.clientHeight <= 248")
    ui_kit.settle(page)
    assert ui_kit.inside(box.bounding_box(), area.locator(".ch").bounding_box())
    g.shot("挑引用", area)
    box.locator("input").fill("莎莎")
    assert box.locator(".ui-refs__item").count() == 2
    box.locator("input").press("Enter")  # 回车挑头一个
    box.locator("input").fill("没有的")
    box.get_by_text("书里没有「没有的」").wait_for()
    page.keyboard.press("Escape")
    box.wait_for(state="detached")
    assert leaf.locator(".ch-ref").first.inner_text().startswith("莎莎")
    leaf.get_by_role("button", name="确定").click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1]["body"] == {"refs": ["person:p2"]}


def test_the_next_stage_card_first_tells_how_the_last_one_ended(show):
    g, area = show("stagenext")
    leaf = area.locator(".ch-leaf")
    told = leaf.inner_text()
    assert "上一段「流民营地」写完了" in told and "没有住处，白品" in told and "已照你的意见重排：节奏松一点" in told
    assert leaf.get_by_label("写完").input_value() == "有人管饭，绿品，有了自己的招"
    # 怎么收的尾、四种结果只给 AI 用，不摆给他看
    assert "怎么样了" not in told and "办成" not in told and leaf.get_by_label("上一段的结尾").count() == 0
    leaf.get_by_label("写完").fill("有人管饭，丢了一只手")
    leaf.get_by_label("名字").fill("改过的名字")  # 结束整张故事卡时用不上
    leaf.get_by_role("button", name="结束这张故事卡").click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1]["body"] == {
        "finish": True,
        "last_after": "有人管饭，丢了一只手",
    }


def test_adding_a_turning_point_to_a_settled_stage_asks_only_that(show):
    g, area = show("addturn")
    leaf = area.locator(".ch-leaf")
    assert "前面写过护罩越来越暗" in leaf.inner_text() and leaf.get_by_label("阶段目标").count() == 0
    leaf.get_by_role("button", name="加上").click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1] == {"id": "idea:s3", "key": "yes", "body": {}}


def test_ideas_for_a_chapter_are_ticked_rewritten_and_swapped(show):
    g, area = show("ideas")
    leaf = area.locator(".ch-leaf")
    write = leaf.get_by_role("button", name="下一步")
    assert write.is_disabled()
    second, third = leaf.locator("[data-idea='2']"), leaf.locator("[data-idea='3']")
    assert "用上旧人：苏清月" in second.inner_text() and "苏清月视角" in third.inner_text()
    second.locator("textarea").click()  # 点进去改字，不算勾
    assert write.is_disabled()
    second.locator("textarea").fill("莎莎拉他去集市，钱袋丢了")
    assert write.is_enabled()  # 改了字就是要它
    # 自己写的在另一边，和修改意见各有一格；换回来，会带上什么写在卡上
    leaf.get_by_role("button", name="‹ 自己写").click()
    leaf.get_by_label("这一章写什么").fill("他去河边")
    assert "勾选的 1 条主意会一起带上" in leaf.inner_text()
    leaf.get_by_role("button", name="让 AI 出主意").click()
    assert "你自己写的会一起带上：他去河边" in leaf.inner_text()
    say = leaf.get_by_label("修改意见")
    say.fill("少打架")
    say.press("Enter")
    leaf.get_by_role("button", name="换一批").and_(leaf.locator(":enabled")).wait_for()
    assert calls(g, "card")[-1] == {
        "id": "idea:c1",
        "key": "redo",
        "text": "少打架",
        "body": {
            "picked": [{"n": 2, "text": "莎莎拉他去集市，钱袋丢了"}],
            "own": "他去河边",
        },  # 改过的，AI 看得到
        "keep": [{"n": 2, "text": "莎莎拉他去集市，钱袋丢了"}],
    }
    assert say.input_value() == "少打架"  # 新的一批到了才清
    leaf.get_by_role("button", name="‹ 自己写").click()
    leaf.get_by_label("这一章写什么").fill("")
    leaf.locator("[data-idea='turn']").click()
    leaf.get_by_label("阶段目标").fill("先活过这个月")
    write.click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1]["body"] == {
        "picked": [{"n": 2, "text": "莎莎拉他去集市，钱袋丢了"}],
        "turn": True,
        "goal": "先活过这个月",
    }


def test_a_stage_can_end_here_from_the_chapter_card(show):
    g, area = show("ideas")
    area.get_by_role("button", name="‹ 自己写").click()
    area.get_by_role("button", name="结束这个阶段").click()
    area.locator(".ch-leaf").wait_for(state="detached")
    assert calls(g, "card")[-1] == {"id": "idea:c1", "key": "end"}


def test_a_turning_point_waits_for_his_choice(show):
    g, area = show("turning")
    leaf = area.locator(".ch-leaf")
    write = leaf.get_by_role("button", name="下一步")
    assert write.is_disabled() and "请先选择" in leaf.inner_text() and "黑旗领：东边另一位领主" in leaf.inner_text()
    leaf.get_by_label("填写其他选择").fill("装死")
    leaf.locator("[data-way='2'] textarea").first.click()  # 写了又去点别的一种：最后点的算
    leaf.get_by_label("第 2 种会怎样").fill("知道他们想要什么")
    write.click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1]["body"] == {"pick": {"n": 2, "effect": "知道他们想要什么"}}


def test_while_the_ai_thinks_again_nothing_can_be_settled_but_it_can_be_stopped(show):
    g, area = show("rethinking")
    leaf = area.locator(".ch-leaf")
    assert "正在想这一章写什么" in leaf.locator(".ch-dots").inner_text()
    leaf.locator("[data-idea='1'] .ch-ck").click()
    for name in ("下一步", "换一批"):
        assert leaf.get_by_role("button", name=name).is_disabled(), name
    area.locator(".ch-stop").click()
    assert "stop-job" in g.log()


def test_a_new_story_is_filled_in_right_here(show):
    g, area = show("story")
    leaf = area.locator(".ch-leaf")
    submit = leaf.get_by_role("button", name="建好这张卡")
    assert submit.is_disabled() and "填了梗概才能建" in leaf.inner_text() and "已存在同名的" not in leaf.inner_text()
    leaf.get_by_role("button", name="AI 生成").click()
    g.page.wait_for_function("document.querySelector('.ch-leaf textarea').value.startsWith('AI 想的梗概')")
    leaf.get_by_label("梗概").fill("他被赶出营地")
    assert leaf.get_by_role("button", name="换一个").count() == 0  # 他自己写的，不给盖掉的机会
    scene = leaf.get_by_label("想看的场景")
    scene.fill("雨里打一架")
    scene.press("Enter")
    scene.fill("雨里打一架")
    leaf.get_by_text("这个场景已经写过了").wait_for()
    scene.fill("请全村吃饭")  # 没点「加上」就建，也算
    leaf.get_by_label("卡名").fill("流民")
    submit.click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1] == {
        "id": "new:card",
        "key": "yes",
        "premise": "他被赶出营地",
        "name": "流民",
        "scenes": ["雨里打一架", "请全村吃饭"],
    }


def test_a_card_he_did_not_fill_in_folds_to_one_line(show):
    _, area = show("ideas")
    area.locator(".ch-ta").fill("他小时候是不是怕水")
    area.locator(".ch-ta").press("Enter")
    slip = area.locator(".ch-slip")
    slip.wait_for()
    assert "定这一章 · 没有填" in slip.inner_text()
    slip.click()
    area.locator(".ch-leaf").wait_for()


def test_batch_takes_everything_in_one_click_or_only_the_ticked(show):
    g, area = show("batch")
    area.locator(".ch-it__name", has_text="窃盗").click()
    assert calls(g, "go") == ["step:s6"]
    area.get_by_role("button", name="采纳 9 样").click()
    area.locator(".ch-leaf").wait_for(state="detached")
    assert calls(g, "card")[-1]["picks"] == [f"n{i}" for i in range(1, 10)]

    g, area = show("batch")
    area.get_by_role("checkbox", name="飞行高丽菜").click()
    area.get_by_role("button", name="采纳 8 样").click()
    area.locator(".ch-leaf").wait_for(state="detached")
    assert "n3" not in calls(g, "card")[-1]["picks"]


def test_ignoring_a_proposal_asks_for_an_optional_reason(show):
    g, area = show("rule")
    area.get_by_role("button", name="忽略").click()
    assert calls(g, "card") == []
    area.get_by_label("原因（可选）").fill("太突然")
    area.get_by_role("button", name="忽略").click()
    area.locator(".ch-leaf").wait_for(state="detached")
    assert calls(g, "card") == [{"id": "rule", "key": "no", "reason": "太突然"}]


def test_edit_proposal_shows_before_and_after(show):
    _, area = show("edited")
    text = area.locator(".ch-diff").first.inner_text()
    assert re.sub(r"\s+", " ", text) == "代价 改前 放完会很累 改后 放完当场倒地，一天只能放一发"
    assert "（空）" in area.locator(".ch-diff").nth(1).inner_text()


def test_cards_queue_up_with_errors_first(show):
    g, area = show("several")
    leaf = area.locator(".ch-leaf")
    assert leaf.get_attribute("data-card") == "error"
    assert area.locator(".ch-more").inner_text() == "还有 2 件待处理 ›"
    area.locator(".ch-more").click()
    assert "inbox" in g.log()
    area.get_by_role("button", name="从中断处继续").click()
    area.locator(".ch-leaf[data-card='question']").wait_for()
    area.get_by_role("button", name="跳过").click()
    area.locator(".ch-leaf[data-card='proposal']").wait_for()
    assert calls(g, "card")[-1] == {"id": "audit", "key": "skip"}
    assert area.locator(".ch-more").count() == 0
    # 页面上点名要处理某一张：它排到最前
    g.page.evaluate(
        "import('./fixtures.js').then((f) => { __cases.several.cards = [f.question, f.promote]; __cases.several.request = { card: 'up' }; })"
    )
    area.locator(".ch-leaf[data-card='confirm']").wait_for()


def test_promote_card_carries_the_optional_name(show):
    g, area = show("promote")
    area.get_by_label("卷名").fill("爆裂红魔")
    area.get_by_role("button", name="升级", exact=True).click()
    assert area.locator(".ch-acts .ui-b1").inner_text() == "正在升级…"
    area.locator(".ch-leaf").wait_for(state="detached")
    assert calls(g, "card") == [{"id": "up", "key": "yes", "text": "爆裂红魔"}]


def test_buttons_stay_reachable_when_a_card_is_very_long(show):
    _, area = show("long")
    leaf, yes = (
        area.locator(".ch-leaf").bounding_box(),
        area.get_by_role("button", name=re.compile("采纳 ")).bounding_box(),
    )
    assert ui_kit.inside(yes, leaf)
    assert area.locator(".ch-box").bounding_box()["height"] >= 45, "记录被卡挤没了"  # 让出高度给卡，还看得见最新一行


# ---- 记录里的行 ----


def test_change_row_shows_the_difference_and_undoes(show):
    g, area = show("talk")
    row = area.locator("[data-row='k3']")
    row.locator(".ch-n__main").click()
    assert "女骑士在酒馆里拦住他们" in row.locator(".ch-detail").inner_text()
    row.get_by_role("button", name="撤销").click()
    row.get_by_text("已撤销").wait_for()
    assert row.get_by_role("button", name="撤销").count() == 0
    assert calls(g, "row") == [{"id": "k3", "action": "undo"}]


def test_thought_is_folded_and_retry_and_resume_work(show):
    g, area = show("talk")
    thought = area.locator(".ch-think")
    assert area.locator(".ch-think__body").count() == 0
    assert thought.text_content().strip() == "已思考 12 秒"  # 还没滚到的行先不画，inner_text 会是空的
    thought.click()
    assert "惠惠只会一招" in area.locator(".ch-think__body").inner_text()
    area.get_by_role("button", name="接着推 ›").click()
    area.get_by_role("button", name="重试").click()
    area.locator(".ch-err").wait_for(state="detached")
    assert calls(g, "row") == [{"id": "k7", "action": "go"}, {"id": "k8", "action": "retry"}]


def test_undo_failure_is_written_under_the_row(show):
    g, area = show("talk")
    g.page.evaluate("__cases.talk.rows.find((r) => r.id === 'k3').text = '已改：会失败的一处'")
    row = area.locator("[data-row='k3']")
    row.get_by_role("button", name="撤销").click()
    row.locator(".ch-fail").wait_for()
    assert row.get_by_role("button", name="撤销").is_enabled()


def test_report_folds_when_new_work_starts_and_stays_folded(show):
    g, area = show("auto")
    assert area.locator(".ch-rp").count() == 1
    g.page.evaluate("__cases.auto.job = { kind: 'write', n: 1, phase: 'writing' }")
    area.locator(".ch-rp").wait_for(state="detached")
    # 刚出来的一行，浏览器排过以后才读得到字（content-visibility），所以等到字对上
    area.locator(".ch-pg__text", has_text=re.compile("^第 1 章 · 正在写正文$")).wait_for()
    area.locator(".ch-stop").click()
    assert "stop-job" in g.log()
    g.page.wait_for_timeout(100)
    assert area.locator(".ch-rp").count() == 0
    area.locator(".ch-n__main", has_text="推演完成").click()
    area.get_by_role("button", name="全部撤销").click()
    area.locator(".ch-rp").get_by_text("已撤销").wait_for()


def test_message_during_a_push_is_marked_as_queued(show):
    _, area = show("pushing")
    area.locator(".ch-ta").fill("队友要有毛病")
    area.locator(".ch-ta").press("Enter")
    area.locator(".ch-u-sub").get_by_text("推完这一步就看", exact=True).wait_for()
    # 进度行一直在最后
    assert area.locator(".ch-row").last.locator(".ch-pg").count() == 1


def test_rewind_asks_first_then_gives_the_words_back(show):
    g, area = show("rule")
    row = area.locator("[data-row='r3']")
    row.hover()
    row.get_by_label("更多操作").click()
    row.get_by_role("button", name="退回到这里").click()
    dialog = g.page.locator("dialog[open]")
    assert "不受影响剧情路线图" in re.sub(r"\s+", "", dialog.inner_text())
    assert calls(g, "row") == []
    assert g.scan() == []
    dialog.get_by_role("button", name="退回", exact=True).click()
    dialog.wait_for(state="detached")
    assert calls(g, "row") == [{"id": "r3", "action": "rewind"}]
    assert area.locator(".ch-u").count() == 0
    assert area.locator(".ch-ta").input_value() == "队友可以很强，但得有毛病，不然太顺了。"


def test_fork_gives_the_words_back_and_waits_for_the_reply(show):
    g, area = show("rule")
    row = area.locator("[data-row='r3']")
    row.get_by_label("更多操作").click()
    g.page.evaluate("__cases.rule.reply = {}")
    fork = row.get_by_role("button", name="从这里分叉")
    sync_api.expect(fork).to_be_disabled()
    g.page.evaluate("__cases.rule.reply = null")
    fork.click()
    sync_api.expect(area.locator(".ch-ta")).to_have_value("队友可以很强，但得有毛病，不然太顺了。")
    assert calls(g, "row") == [{"id": "r3", "action": "fork"}]


# ---- 输入框上的标签和清单 ----


def test_quotes_and_notes_can_be_dropped_and_notes_visited(show):
    g, area = show("talk")
    area.get_by_label("去掉引用").first.click()
    assert calls(g, "drop-quote") == ["q1"] and area.locator(".ch-tag--quote").count() == 1
    area.locator(".ch-tag--notes").click()
    area.locator(".ch-tray__go").nth(1).click()
    assert calls(g, "go") == ["step:s9"]
    g.shot("清单", area.locator(".ch"))
    area.get_by_label("删除这条").first.click()
    assert area.locator(".ch-tag--notes").inner_text().startswith("要交给 AI 的 2 条")
    area.get_by_role("button", name="只改这 2 条").click()
    area.get_by_role("button", name="改完接着做").click()
    assert g.log().splitlines()[-2:] == ["only-notes", "handoff"]


def test_the_box_on_top_says_what_is_next_or_what_is_running(show):
    g, area = show("notesdone")
    box = area.locator(".ui-next")
    box.get_by_text("定第 5 章").click()
    assert g.log().splitlines()[-1] == "next"
    g, area = show("pushing")
    assert "写第 5 章" in area.locator(".ui-next").inner_text()
    area.locator(".ui-next").get_by_role("button", name="停").click()
    assert "stop-job" in g.log()
    # 有意见要交，又有一件等他定的：先定
    _, area = show("choose")
    assert area.get_by_role("button", name="改完接着做").count() == 0


# ---- 切换对话 ----


def test_switch_rename_and_remove_a_conversation(show):
    g, area = show("notesdone")
    area.locator(".ch-ses__now").click()
    pop = area.locator(".ch-ses__pop")
    ui_kit.settle(g.page)
    g.shot("切换对话", area.locator(".ch"))
    row = pop.locator(".ch-ses__row", has_text="魔剑归谁")
    row.hover()
    row.get_by_label("改名").click()
    name = pop.get_by_label("对话名称")
    name.fill("会失败")
    name.press("Enter")
    pop.locator(".ui-edit__err").wait_for()
    assert name.input_value() == "会失败"
    name.press("Escape")  # 只收这次改名，单子还开着
    assert name.count() == 0 and pop.is_visible()
    row.hover()
    row.get_by_label("改名").click()
    name.fill("御剑的魔剑")
    name.press("Enter")
    pop.get_by_text("御剑的魔剑").wait_for()

    row = pop.locator(".ch-ses__row", has_text="巫妖店主")
    row.hover()
    row.get_by_label("删除").click()
    asked = g.page.locator("dialog[open]")
    assert "已写入书中的内容" in asked.inner_text() and "无法恢复" in asked.inner_text()
    asked.get_by_role("button", name="取消").click()
    assert pop.locator(".ch-ses__row").count() == 4
    row.hover()
    row.get_by_label("删除").click()
    asked.get_by_role("button", name="删除", exact=True).click()
    sync_api.expect(pop.locator(".ch-ses__row")).to_have_count(3)
    assert calls(g, "remove") == ["c"]

    pop.get_by_text("第一张卡在哪里收尾").click()
    assert calls(g, "open-session") == [{"id": "d", "row": ""}]
    assert pop.count() == 0 and "第一张卡在哪里收尾" in area.locator(".ch-ses__now").inner_text()
    area.locator(".ch-ses__now").click()
    g.page.keyboard.press("Escape")
    assert pop.count() == 0


def test_search_finds_a_sentence_and_goes_to_it(show):
    g, area = show("thread")
    area.locator(".ch-ses__now").click()
    box = area.get_by_label("搜索对话内容")
    box.fill("没有的词")
    area.get_by_text("无匹配结果").wait_for()
    box.fill("失败")
    area.locator(".ch-ses__err").wait_for()
    box.fill("蟾蜍")
    hit = area.locator(".ch-ses__go", has_text="我：巨型蟾蜍")
    hit.click()
    found = area.locator(".ch-row--found")
    found.wait_for()
    g.page.wait_for_timeout(200)
    assert found.get_attribute("data-row") == "h0"
    assert ui_kit.inside(found.bounding_box(), area.locator(".ch-box").bounding_box(), 12)
    assert area.locator(".ch-toend").count() == 1  # 停在那一句，没有被拉到底


def test_loading_and_failed_conversations(show):
    g, area = show("loaderror")
    area.get_by_role("button", name="重试").click()
    assert "reload" in g.log()
    _, area = show("loading")
    assert "正在读取" in area.locator(".ch-box").inner_text()


def test_next_step_is_only_offered_when_idle(show):
    g, area = show("error")
    assert area.get_by_role("button", name="写第 2 章").count() == 0  # 第 2 章断在半路，只能先继续
    area.locator(".ch-n__main", has_text="第 1 章写完了").click()
    assert area.get_by_role("button", name="写第 2 章").count() == 0
    area.get_by_role("button", name="从中断处继续").click()
    area.get_by_role("button", name="写第 2 章").click()
    assert calls(g, "row") == [{"id": "rc", "action": "next"}]
    # 这一份上写的已经不是现在的下一步了：只留字，不给按钮
    g.page.evaluate("__cases.error.next = { kind: 'chapter', label: '定第 3 章', target: 'card:k1' }")
    area.get_by_role("button", name="写第 2 章").wait_for(state="detached")
    assert "第 1 章写完了" in area.locator(".ch-rp").inner_text()


def test_deleting_an_earlier_chapter_does_not_lose_the_card_he_is_filling(show):
    """卡摆着的时候前面删了一章，第几章变了：卡还在，他打的字、勾的都在，还能交。"""
    g, area = show("ideas")
    leaf = area.locator(".ch-leaf")
    leaf.get_by_role("button", name="‹ 自己写").click()
    leaf.get_by_label("这一章写什么").fill("他去河边")
    g.page.evaluate("Object.assign(__cases.ideas.cards[0].draft, { no: 26 })")
    g.page.evaluate("Object.assign(__cases.ideas.cards[0], { title: '第 26 章写什么？' })")
    leaf.get_by_text("第 26 章写什么？").wait_for()
    assert leaf.get_by_label("这一章写什么").input_value() == "他去河边"
    leaf.get_by_role("button", name="下一步").click()
    leaf.wait_for(state="detached")
    assert calls(g, "card")[-1]["body"]["own"] == "他去河边"


def test_a_second_quick_press_does_not_hit_what_just_replaced_the_button(show):
    """点完「确定」，同一处换成了「撤销」「停止」：头一秒按不动。"""
    g, area = show("stage")
    g.page.evaluate("__cases.stage.rows.push({ id: 'u1', kind: 'done', mark: 'yes', text: '定下了', change_id: 'g1' })")
    area.locator(".ch-leaf").get_by_role("button", name="确定").click()
    area.locator(".ch-leaf").wait_for(state="detached")
    undo = area.get_by_role("button", name="撤销").bounding_box()
    g.page.mouse.click(undo["x"] + 8, undo["y"] + 8)
    assert calls(g, "row") == []
    g.page.wait_for_timeout(1100)
    undo = area.get_by_role("button", name="撤销").bounding_box()
    g.page.mouse.click(undo["x"] + 8, undo["y"] + 8)
    g.page.wait_for_timeout(200)
    assert calls(g, "row") == [{"id": "u1", "action": "undo"}]


def test_a_long_card_says_there_is_more_below_and_keeps_its_title_and_buttons(show):
    g, area = show("stagenext")
    g.page.add_style_tag(content=".g-box.g-chat { height: 620px }")
    leaf = area.locator(".ch-leaf")
    g.page.wait_for_function("document.querySelector('.ch-leaf--more')")
    g.shot("长卡_下面还有", area.locator(".ch"))
    for where in ("0", "9999"):
        leaf.evaluate(f"(e) => (e.scrollTop = {where})")
        g.page.wait_for_timeout(150)
        box = leaf.bounding_box()
        for part in (leaf.locator(".ch-leaf__title"), leaf.get_by_role("button", name="确定")):
            assert ui_kit.inside(part.bounding_box(), box, slack=1)
    assert area.locator(".ch-leaf--more").count() == 0  # 到底了就不说
    assert leaf.get_by_label("修改意见").is_visible()


def test_page_can_put_words_into_the_composer(show):
    g, area = show("empty")
    area.locator(".ch-ta").fill("已经打的")
    g.page.evaluate("__cases.empty.request = { text: '这一步在对话中讨论：' }")
    sync_api.expect(area.locator(".ch-ta")).to_have_value("这一步在对话中讨论：\n已经打的")
    assert area.locator(".ch-ta").evaluate("(e) => e === document.activeElement")


def test_short_window_with_tray_and_long_card_keeps_everything_inside(show):
    g, area = show("long")
    g.page.add_style_tag(content=".g-box.g-chat { height: 700px }")
    area.locator(".ch-tag--notes").click()
    g.page.wait_for_timeout(200)
    panel = area.locator(".ch").bounding_box()
    for part in (".ch-box", ".ch-in", ".ctb"):
        assert ui_kit.inside(area.locator(part).bounding_box(), panel), part
    assert area.locator(".ch-leaf").bounding_box()["height"] > 70
    assert area.locator(".ch-tray__list").bounding_box()["height"] > 30


# ---- 出一点错不能连累整段对话 ----


def test_every_kind_of_job_has_a_line_and_unknown_ones_do_not_break_the_log(show):
    g, area = show("talk")
    rows = area.locator(".ch-row").count()
    for kind, text in {"promote": "正在升级为卷", "以后新加的": "AI 正在处理"}.items():
        g.page.evaluate("(kind) => (__cases.talk.job = { kind })", kind)
        area.locator(".ch-pg__text", has_text=text).wait_for()
        assert area.locator("[data-row]").count() == rows


def test_one_broken_message_leaves_the_others_alone(show):
    g, area = show("auto")
    rows = area.locator("[data-row]").count()
    g.page.evaluate(
        "__cases.auto.rows.push({ id: 'bad1', kind: 'report', title: '缺了一块的交代', sections: [{ kind: 'changed' }] }, { id: 'bad2', kind: '以后新加的' }, { id: 'ok', kind: 'hint', text: '后面的照常' })"
    )
    area.locator("[data-row='ok']").wait_for()
    assert area.locator("[data-row='bad1']").inner_text() == "这条消息无法显示。"
    assert area.locator("[data-row='bad2']").inner_text() == "这条消息无法显示。"
    assert area.locator("[data-row='ok']").inner_text() == "后面的照常"
    assert area.locator("[data-row]").count() == rows + 3
    # 故意弄坏的，Vue 会为它报一句警告，不算页面的错
    g.page.evaluate("window.__galleryWarnings = []")


def test_viewing_the_same_folded_card_again_opens_it(show):
    g, area = show("choose")
    look = "__cases.choose.request = { card: 'q3' }"
    g.page.evaluate(look)
    area.locator(".ch-leaf__fold").click()
    assert area.locator(".ch-leaf").count() == 0
    g.page.evaluate(look)
    area.locator(".ch-leaf").wait_for()


def test_half_typed_message_stays_with_its_conversation(show):
    g, area = show("notesdone")
    words = area.locator(".ch-ta")
    words.fill("写到一半的话")
    area.locator(".ch-ses__now").click()
    area.locator(".ch-ses__go", has_text="魔剑归谁").click()
    sync_api.expect(words).to_have_value("")
    first = g.page.evaluate("__cases.notesdone.sessions.find((s) => s.title !== '魔剑归谁').id")
    g.page.evaluate("(id) => (__cases.notesdone.sessionId = id)", first)
    sync_api.expect(words).to_have_value("写到一半的话")


def test_failed_removal_says_why_in_the_dialog(show):
    g, area = show("notesdone")
    g.page.evaluate("window.__failRemove = true")
    area.locator(".ch-ses__now").click()
    row = area.locator(".ch-ses__row", has_text="巫妖店主")
    row.hover()
    row.get_by_label("删除").click()
    asked = g.page.locator("dialog[open]")
    asked.get_by_role("button", name="删除", exact=True).click()
    asked.locator("[role='alert']").wait_for()
    assert "没有响应" in asked.locator("[role='alert']").inner_text()
    assert area.locator(".ch-ses__row").count() == 4
