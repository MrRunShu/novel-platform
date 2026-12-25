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
    for name in ("long", "talk", "push", "wide"):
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


def test_old_styles_loaded_together_change_nothing(ui_site):
    probe = """() => [".ch", ".ch-u", ".ch-a", ".ch-md", ".ch-cg", ".ch-x", ".ch-ta", ".ch-send", ".ch-tag", ".ch-n__main", ".ch-md li"].map((c) => {
      const el = document.querySelector(c), cs = getComputedStyle(el), r = el.getBoundingClientRect();
      return [c, cs.color, cs.backgroundColor, cs.fontSize, cs.fontFamily, cs.margin, Math.round(r.width), Math.round(r.height)];
    })"""
    alone, both = (
        ui_kit.Gallery(ui_site, PAGE, 1600, "?case=talk"),
        ui_kit.Gallery(ui_site, PAGE, 1600, "?case=talk&old=1"),
    )
    try:
        assert both.page.evaluate(
            "[...document.styleSheets].some((s) => (s.href || '').endsWith('/css/components.css'))"
        )
        assert both.page.evaluate(probe) == alone.page.evaluate(probe)
    finally:
        alone.close()
        both.close()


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


def test_push_card_says_what_is_missing(show):
    g, area = show("push")
    start = area.get_by_role("button", name="开始推")
    assert area.locator(".ch-need").inner_text() == "缺少「节奏」" and start.is_disabled()
    area.get_by_text("紧张").click()
    assert start.is_enabled()
    ending = area.get_by_label("终点")
    ending.fill("")
    assert area.locator(".ch-need").inner_text() == "缺少「终点」" and start.is_disabled()
    ending.fill("还清欠债")
    area.get_by_text("推几步就停").click()
    area.get_by_label("步数").fill("3")
    area.get_by_text("完全不问").click()
    start.click()
    area.locator(".ch-leaf").wait_for(state="detached")
    assert calls(g, "card") == [
        {
            "id": "push",
            "key": "yes",
            "origin": "和真和阿克娅到了异世界，身上一分钱都没有",
            "ending": "还清欠债",
            "until": "steps",
            "mode": "auto",
            "steps": 3,
            "pace": "tense",
        }
    ]


def test_batch_takes_everything_in_one_click_or_only_the_ticked(show):
    g, area = show("batch")
    area.locator(".ch-it__name", has_text="窃盗").click()
    assert calls(g, "go") == ["step:s6"]
    area.get_by_role("button", name="采纳所选 9 样").click()
    area.locator(".ch-leaf").wait_for(state="detached")
    assert calls(g, "card")[-1]["picks"] == [f"n{i}" for i in range(1, 10)]

    g, area = show("batch")
    area.get_by_role("checkbox", name="飞行高丽菜").click()
    area.get_by_role("button", name="采纳所选 8 样").click()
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
        area.get_by_role("button", name=re.compile("采纳所选")).bounding_box(),
    )
    assert ui_kit.inside(yes, leaf)
    assert area.locator(".ch-box").bounding_box()["height"] >= 70, "记录被卡挤没了"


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
    assert thought.inner_text().strip() == "已思考 12 秒"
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
    assert area.locator(".ch-pg__text").inner_text() == "第 1 章 · 正在写正文"
    assert area.get_by_role("button", name="交给 AI").is_disabled()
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
    assert area.locator(".ch-u-sub").inner_text() == "推完这一步就看"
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
    area.get_by_role("button", name="交给 AI", exact=True).click()
    assert g.log().splitlines()[-2:] == ["only-notes", "handoff"]


def test_handoff_is_grey_with_a_reason_while_a_card_waits(show):
    _, area = show("choose")
    button = area.get_by_role("button", name="交给 AI", exact=True)
    assert button.is_disabled() and button.get_attribute("title") == "请先处理上方的待确认项"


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
    assert "已写入书中的内容" in asked.inner_text() and "可以撤销" in asked.inner_text()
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
    for kind, text in {"expand": "正在展开阶段卡", "plan": "正在规划章节", "以后新加的": "AI 正在处理"}.items():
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
