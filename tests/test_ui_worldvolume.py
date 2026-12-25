"""世界观页和卷纲页（frontend/js/worldpage、volumepage）：用无头浏览器打开 tests/ui_gallery_worldvolume，1600 和 1280 两种窗口宽各跑一遍。

演示页里有一份假后端（fakeWorld.js），改了真的会变，所以能把一件事从头点到尾。开页面、抓报错、量出框和界面底座共用。
设了环境变量 UI_GALLERY_SHOTS=<文件夹> 就把几处的截图存进去。
"""

from itertools import pairwise

import pytest
import ui_kit

pytest.importorskip("playwright.sync_api")

PAGE = "/tests/ui_gallery_worldvolume/"
HERO = "[data-card='person:1@12'] .wp-pb"

# 盖在上面的东西（翻开的卡、抽屉、小窗）下面的字看不见，量重叠时先藏起来。
# 底座的路线图里「当前」会压住分区里的字，已写进施工记录，这里不重复报
UNCOVER = """() => {
  const hide = (el) => (el.style.visibility = "hidden");
  const others = (el) => [...el.parentElement.children].filter((x) => x !== el).forEach(hide);
  const over = document.querySelector(".wp-stage, .wp-ps");
  if (over) others(over);
  const drawer = document.querySelector(".wp-hv");
  if (drawer) document.querySelectorAll(".wp-row").forEach(hide);
  if (document.querySelector(".wp-pk")) document.querySelectorAll(".wp-sheet, .wp-head").forEach(hide);
  // 故意先露三行的长文字：截断在外层，量尺只认得截断在自己身上的
  document.querySelectorAll(".wp-clamp").forEach(hide);
  document.querySelectorAll(".rt-now, .vp-strip .rt-linecard").forEach(hide);
}"""


class Scene:
    def __init__(self, site, width: int, name: str):
        self.g = ui_kit.Gallery(site, PAGE, width, f"?scene={name}")
        self.page = self.g.page
        self.page.set_default_timeout(6000)
        self.name = name

    def __call__(self, selector: str, has: str | None = None):
        return self.page.locator(selector, has_text=has) if has else self.page.locator(selector)

    def click(self, selector: str, has: str | None = None) -> None:
        self(selector, has).first.click()

    def kind(self, name: str) -> None:
        self.click(".wp-cat .wp-cr", name)

    def hero(self) -> None:
        self.kind("势力与种族")
        self.click(".wp-fach", "南渡口")
        self.click(HERO)
        self.page.wait_for_timeout(350)

    def text(self, selector: str) -> str:
        return self(selector).first.inner_text()

    def fail_next(self, reason: str) -> None:
        self.page.evaluate("(r) => (window.__fail = r)", reason)

    def log(self) -> str:
        return self(".g-log").text_content()

    def settle(self) -> None:
        self.page.wait_for_timeout(350)

    def clean(self, shot: str = "") -> None:
        """没有出框、重叠、多余的滚动条。"""
        self.settle()
        if shot:
            self.g.shot(shot)
        self.page.evaluate(UNCOVER)
        found = self.g.scan()
        assert found == [], found
        self.page.evaluate(
            "() => document.querySelectorAll('[style*=visibility]').forEach((e) => (e.style.visibility = ''))"
        )


@pytest.fixture(params=sorted(ui_kit.SIZES), ids=lambda w: f"{w}宽")
def show(request, ui_site):
    opened = []

    def go(name: str) -> Scene:
        opened.append(Scene(ui_site, request.param, name))
        return opened[-1]

    yield go
    problems = [p for s in opened for p in s.g.all_problems()]
    for s in opened:
        s.g.close()
    assert problems == []


# ---- 世界观页：样子 ----


@pytest.mark.parametrize("scene", ["world", "world-crowded"])
def test_every_kind_fits(show, scene):
    s = show(scene)
    for name in [
        "世界前提",
        "威胁",
        "规则",
        "力量体系",
        "势力与种族",
        "地点",
        "物品与资源",
        "日常",
        "秘密与留白",
        "历史",
    ]:
        s.click(".wp-cat .wp-cr:not(.wp-par)" if name != "规则" else ".wp-cat .wp-sub", name)
        if name == "势力与种族":
            s.click(".wp-fach", "南渡口")
        s.clean(f"{scene}_{name}")


def test_empty_loading_and_error(show):
    s = show("world-empty")
    assert s.text(".wp-tagl") == "未选模板"
    assert s(".wp-hero").is_visible()
    s.clean("空书")
    s.kind("地点")
    assert s(".wp-empty").is_visible() and "蓝本" in s.text(".wp-empty")
    s.clean()
    s.kind("力量体系")
    assert "暂无力量体系" in s.text(".wp-empty")
    s.kind("势力与种族")
    assert s.text(".wp-facbtn") == "未分配"
    s.clean()

    assert "正在读取" in show("world-loading")(".ui-state").inner_text(timeout=3000)
    e = show("world-error")
    e.click(".ui-state .ui-lk")
    assert "retry" in e.log()


def test_sheets_and_drawer_fit_when_crowded(show):
    s = show("world-crowded")
    s.kind("地点")
    s.click(".wp-card .wp-cb", "名字特别长的第 0 个")
    s.clean("挤_翻开的条目")
    s.click(".wp-oact button", "修改")
    s.clean("挤_修改条目")
    s.click(".wp-oact button", "取消")
    s.click(".wp-oh .ui-lk", "放回")
    s.hero()
    s(".wp-rtabs").wait_for()  # 内容多：自动换成分标签的版
    for tab in ["能力", "资源", "关系", "身份和经历", "相关的线"]:
        s.click(".wp-rtabs .wp-tab", tab)
        s.clean(f"挤_人物_{tab}")
    s.click(".wp-pch .ui-lk", "AI 提出 1 处变化")
    s.clean("挤_变化记录")
    s.click(".wp-hvh .ui-icon")
    s.click(".wp-oact button", "修改")
    s.clean("挤_修改人物")


# ---- 世界观页：操作 ----


def test_open_edit_and_put_back_an_entry(show):
    s = show("world")
    s.kind("地点")
    s.click("[data-card='entry:18'] .wp-cb")
    assert s.text(".wp-pos") == "2 / 5"
    s.click(".wp-oact button", "修改")
    # 打 @ 弹出挑引用，回车插进光标处；退格一次删掉整颗
    box = s(".wp-ef .wp-rt").first
    box.click()
    s.page.keyboard.press("End")
    s.page.keyboard.type("旁边是@")
    s(".wp-pk").wait_for()
    s.clean("挑引用")
    s.page.keyboard.type("市集")
    s.page.keyboard.press("Enter")
    assert box.locator(".wp-ref .wp-c2").inner_text() == "市集船"
    s.page.keyboard.type("和@")
    s.page.keyboard.type("长堤")
    s.page.keyboard.press("Enter")
    assert box.locator(".wp-ref").count() == 2
    s.page.keyboard.press("Backspace")
    assert box.locator(".wp-ref").count() == 1
    # 保存失败：字还在，写明原因；再存一次成功
    s.fail_next("磁盘满了")
    s.click(".wp-oact .ui-b1")
    s(".wp-oact .fm-warn").wait_for()
    assert s.text(".wp-oact .fm-warn") == "磁盘满了"
    assert box.locator(".wp-ref").count() == 1
    s.click(".wp-oact .ui-b1")
    s(".wp-on2").wait_for()
    assert "旁边是" in s.text(".wp-otx") and "@" not in s.text(".wp-otx") and s.text(".wp-otx .wp-c2") == "市集船"
    assert "[[entry:20|市集船]]" in s.log()
    assert "AI 已能用到" in s.text(".wp-sync")
    # 点引用跳过去，再放回
    s.click(".wp-otx .wp-ref")
    s.settle()
    assert s.text(".wp-on2") == "市集船"
    s.page.mouse.click(*ui_kit.center(s(".wp-cat .wp-cath")))
    s.click(".wp-oh .ui-lk", "放回")
    s(".wp-open").wait_for(state="detached")


def test_missing_fields_block_and_duplicates_only_warn(show):
    s = show("world")
    s.kind("威胁")
    s.click(".wp-addt")
    ok = s(".wp-new .ui-b1")
    assert ok.is_disabled() and s.text(".wp-new .fm-need") == "缺少「名字」「一句话」"
    s.clean("新建一条")
    s(".wp-new input").first.fill("灯油")
    s(".wp-new .wp-rt").first.fill("已经有同名的物品")
    assert s.text(".wp-new .fm-warn") == "已存在同名的"
    assert ok.is_enabled()
    ok.click()
    s(".wp-new").wait_for(state="detached")
    card = s("[data-card]", "已经有同名的物品")
    assert card.count() == 1 and "已保存" in card.inner_text()


def test_ai_draft_fills_the_form_without_creating(show):
    s = show("world")
    s.kind("势力与种族")
    s.click(".wp-ph .ui-lk", "新建派系")
    s.click(".wp-new .ui-seg__opt", "AI 起草")
    s(".wp-new input").fill("替人守夜的一群人")
    s.fail_next("模型没有回应")
    s.click(".wp-new .ui-ai")
    s(".wp-new .fm-warn").wait_for()
    assert s(".wp-new input").input_value() == "替人守夜的一群人"
    s.click(".wp-new .ui-ai")
    s(".wp-aidr").wait_for()
    assert s(".wp-new input").first.input_value() == "守夜人"
    assert "请求 createEntry" not in s.log()
    s.clean("AI 起草好了")
    s.click(".wp-new .ui-b1")
    s(".wp-fac.wp-opened .wp-facbtn", "守夜人").wait_for()  # 建好自动展开


def test_secrets_are_an_ordinary_kind(show):
    """秘密与留白就是普通的一类：不分两种，也没有「待揭」「第几章揭开」。"""
    s = show("world")
    s.kind("秘密与留白")
    s.click(".wp-addt")
    assert s(".wp-new .fm-f").count() == 3 and s(".wp-new .wp-opt").count() == 0
    s(".wp-new input").first.fill("井底的声音")
    s(".wp-new .wp-rt").first.fill("谁也不知道是什么")
    s.click(".wp-new .ui-b1")
    s("[data-card]", "井底的声音").wait_for()
    assert "揭" not in s(".wp-pane").inner_text()


def test_confirm_drop_shelve_and_delete(show):
    s = show("world")
    s.kind("势力与种族")
    s.click(".wp-ph button", "全部确认（2）")
    s(".wp-ph button", "全部确认").wait_for(state="detached")
    assert '["accept",["entry:16","person:6"]]' in s.log()
    s.kind("物品与资源")
    s.click("[data-card='entry:25'] .wp-cb")
    s.click(".wp-sugi button", "确认")
    s.page.wait_for_function("document.querySelectorAll('.wp-sugi').length === 1")
    s.click(".wp-sugi button", "忽略")
    s(".wp-sugi").wait_for(state="detached")
    assert s(".wp-bl").count() == 2
    # 收进备用，再启用回来
    s.click(".wp-oact button", "收进备用")
    s(".wp-open").wait_for(state="detached")
    s.click(".wp-spare .ui-lk")
    s.click(".wp-sx button")
    s("[data-card='entry:25']").wait_for()
    # 删派系：说清什么不受影响；人回到未分配
    s.kind("势力与种族")
    s.click(".wp-facbtn", "盐田")
    s.click(".wp-opened .wp-facmore button")
    s.click(".wp-oact button", "删除")
    dialog = s("dialog[open]").inner_text()
    assert "未分配" in dialog and "可以撤销" in dialog and "无法恢复" not in dialog
    s.fail_next("这个派系正在被推演用到")
    s.click("dialog .ui-del")
    s("dialog .fm-warn").wait_for()
    s.click("dialog .ui-del")
    s("dialog").wait_for(state="detached")
    s.click(".wp-fac.wp-free .wp-fach")
    assert "盐婆" in s.text(".wp-fac.wp-free .wp-pg")


def test_person_edit_saves_everything_at_once(show):
    s = show("world")
    s.hero()
    s.click(".wp-oact button", "修改")
    s.clean("修改人物")
    s(".wp-numbox button").nth(1).click()  # 闭气 7 → 8
    s.click(".wp-plus", "从力量体系里挑")
    s(".wp-pkq input").fill("守夜灯")
    s.page.keyboard.press("Enter")
    s.click(".wp-plus", "加归属")
    s.click(".wp-pko", "盐田")
    s.click(".wp-mk", "设为主要")
    s("input[placeholder='例：中毒']").fill("发低烧")  # 没点「添加」就保存，也算
    s.click(".wp-oact .ui-b1")
    s(".wp-pe").wait_for(state="detached")
    assert "闭气8" in s.text(".wp-tiles").replace(" ", "").replace("\n", "")
    assert "守夜灯" in s.text(".wp-tiles")
    assert s(".wp-pillb.wp-bad", "发低烧").count() == 1
    assert s(".wp-aff .wp-c2").all_inner_texts() == ["盐田", "南渡口"]


def test_changes_are_chained_by_chapter(show):
    s = show("world")
    s.hero()
    s.click("[data-track='item:6']")
    s.page.wait_for_function("document.querySelectorAll('.wp-hvr').length === 3")
    assert s(".wp-hvr .wp-ftx").first.inner_text().split() == ["55", "→", "40"]
    s.clean("变化记录")
    # 补记一次更早的：现在的值不变，前后自动接上
    s.click(".wp-addb button")
    assert s(".wp-af .ui-b1").is_disabled()
    s.clean("添加变化")
    s.click(".wp-chs")
    s(".wp-chd input").fill("61")
    s.click(".wp-cho")
    s("input[placeholder^='填新的数']").fill("70")
    s.click(".wp-af .ui-b1")
    s(".wp-af").wait_for(state="detached")
    s.page.wait_for_function("document.querySelectorAll('.wp-hvr').length === 4")
    assert [t.split() for t in s(".wp-hvr .wp-ftx").all_inner_texts()] == [
        ["70", "→", "40"],
        ["55", "→", "70"],
        ["20", "→", "55"],
        ["20"],
    ]
    assert "40" in s.text(".wp-tile.wp-res .wp-tv")
    # 删最新一次：现在的值退回去
    row = s(".wp-hvr").first
    row.hover()
    row.locator(".wp-ra button", has_text="删除这一次").click()
    assert "可以撤销" in s("dialog[open]").inner_text()
    s.click("dialog .ui-del")
    s.page.wait_for_function("document.querySelectorAll('.wp-hvr').length === 3")
    assert "70" in s.text(".wp-tile.wp-res .wp-tv")
    s.click(".wp-quote") if s(".wp-quote").count() else None
    s(".wp-hvr").nth(2).hover()
    assert s(".wp-hvr").nth(2).locator(".wp-ra").count() == 0  # 开场那一行不能改不能删


def test_proposed_change_is_accepted_in_the_drawer(show):
    s = show("world-crowded")
    s.hero()
    s.click(".wp-tile.wp-prop .wp-mark")
    s.click(".wp-hvr.wp-ai button", "确认")
    s(".wp-hvr.wp-ai").wait_for(state="detached")
    assert s.text(".wp-hvr .wp-to") == "四级 海灯"
    assert s(".wp-tile.wp-prop").count() == 0


def test_states_get_added_and_ended(show):
    s = show("world")
    s.hero()
    s.click(".wp-cdr .ui-lk", "加状态")
    s(".wp-af input").first.fill("中毒")
    s.click(".wp-af .ui-b1")
    s(".wp-pillb", "中毒").wait_for()
    s.click(".wp-addb button")
    s.click(".wp-endb")
    assert s(".wp-af .ui-b1").is_enabled()
    s.click(".wp-af .ui-b1")
    s(".wp-hvr .wp-to", "已经结束").wait_for()


def test_relations_are_kept_on_each_side(show):
    s = show("world")
    s.hero()
    s.click(".wp-relrow .wp-relb", "欠他一条命")
    s.clean("关系的变化")
    assert "还没写" in s.text(".wp-oth")
    s.click(".wp-oth .ui-lk", "给他也建一条")
    s.page.wait_for_function("document.querySelector('.wp-pn')?.textContent === '老秦'")
    s(".wp-rnow").wait_for()
    assert "沈渡怎么看老秦" in s.text(".wp-oth")
    # 改这一边，那一边不动
    s.click(".wp-rh1 .ui-lk", "修改")
    s(".wp-rh .ui-edit input").fill("嫌他话多")
    s.page.keyboard.press("Enter")
    s(".wp-rnow", "嫌他话多").wait_for()
    assert "欠他一条命" in s.text(".wp-oth .wp-t")
    s.click(".wp-hv .wp-backb")
    assert s.text(".wp-pn") == "沈渡"
    # 新建：没有的人才列；建好直接看到它
    s.click(".wp-relbox .ui-lk", "新建关系")
    assert s(".wp-rnl .wp-pko", "老秦").count() == 0
    s.clean("新建关系")
    s.click(".wp-rnl .wp-pko", "盐婆")
    s("input[placeholder^='用你自己的话']").fill("听她讲过没涨潮时的路")
    s.click(".wp-rh .ui-b1")
    s(".wp-rnow", "没涨潮时的路").wait_for()
    s.click(".wp-rh1 .ui-lk", "删除这条关系")
    assert "可以撤销" in s("dialog[open]").inner_text() and "盐婆" in s("dialog[open]").inner_text()
    s.click("dialog .ui-del")
    s(".wp-hv").wait_for(state="detached")


def test_no_changes_before_the_first_chapter(show):
    s = show("world-unwritten")
    s.hero()
    assert s.text(".wp-pch .ui-one") == "故事开场时的样子"
    assert s(".wp-mark").count() == 0 and s(".wp-cdr .ui-lk").count() == 0
    s.click(".wp-relb")
    assert s(".wp-addb").count() == 0
    assert "还没有写好的章" in s.text(".wp-hvft")


def test_power_system_unfolds_and_grows(show):
    s = show("world")
    s.kind("力量体系")
    assert s(".wp-col").count() == 1
    s.click(".wp-ci", "引路灯")
    s.click(".wp-ci", "三级 塔灯")
    assert s(".wp-col").count() == 3
    assert s.text(".wp-who").endswith("沈渡")
    s.settle()
    s.clean("力量体系")
    s(".wp-col").nth(1).locator(".wp-cadd").click()
    s(".wp-new input").first.fill("六级 日灯")
    s.clean("新建一项")
    s.click(".wp-new .ui-b1")
    s(".wp-ci.wp-on", "六级 日灯").wait_for()
    s.click(".wp-pwd .ui-lk", "修改")
    s(".wp-pwd input").first.fill("六级 天灯")
    s.click(".wp-pwd .ui-b1")
    s(".wp-ci.wp-on", "六级 天灯").wait_for()
    s.click(".wp-pwd .ui-lk", "删除")
    s.click("dialog .ui-del")
    s(".wp-ci", "六级").wait_for(state="detached")
    s.click(".wp-ghost")
    s(".wp-coldraft input").first.fill("第四层")
    s.clean("新建一层")
    s.click(".wp-coldraft .wp-opt", "共用一份")
    s.click(".wp-coldraft .ui-b1")
    s(".wp-coldraft").wait_for(state="detached")
    assert '"name":"第四层","shared":true' in s.log()
    # 从人物的牌面跳过来，选中那一项
    s.hero()
    s.click(".wp-tile .wp-tb0")
    assert s.text(".wp-pwd .wp-on2") == "三级 塔灯"


def test_template_preview_is_readonly_and_use_stays_on_blueprint(show):
    s = show("world-empty")
    s.click("[data-card='template:t-sword'] button", "预览")
    s(".wp-pvbar").wait_for()
    assert s(".wp-addt").count() == 0 and s(".wp-nkb").count() == 0
    s.clean("预览模板")
    s.kind("势力与种族")
    assert s(".wp-fac.wp-free").count() == 0
    s.click(".wp-pvbar button", "退出预览")
    assert "刚看过" in s.text("[data-card='template:t-sword']")
    s.click("[data-card='template:t-sea'] button", "使用")
    s(".wp-set").wait_for()
    assert s.text(".wp-next.wp-just .wp-nt") == "接下来可以："
    s.clean("用上模板")
    # 已经有模板：先说清会换掉什么
    s.click("[data-card='template:t-lord'] button", "换成这份")
    assert "你改过的" in s("dialog[open]").inner_text()
    s.click("dialog .ui-b2")
    s.click(".wp-tab", "我的要求")
    s(".wp-reqc").first.locator(".wp-rt").fill("要有冬天")
    s(".wp-reqc").first.locator(".ui-b1").click()
    s(".wp-reqi", "要有冬天").wait_for()


def test_template_is_locked_once_written(show):
    s = show("world")
    s.click(".wp-bp")
    assert s(".wp-lock").is_visible()
    assert s(".wp-tpa .ui-b1").count() == 0 and s(".wp-tpa .ui-b2").count() == 3
    s.clean("锁住")


def test_new_kind_rename_and_delete(show):
    s = show("world")
    s.click(".wp-nkb")
    s(".wp-new input").first.fill("歌谣")
    assert "歌谣" in s.text(".wp-crdraft")
    s(".wp-new input").nth(1).fill("船上唱的歌")
    s.click(".wp-new .wp-opt", "告示")
    s.click(".wp-new .ui-b1")
    s(".wp-title", "歌谣").wait_for()
    s.click(".wp-ph button", "改名")
    s(".wp-rename input").first.fill("威胁")
    assert s(".wp-rename .ui-b1").is_disabled()
    s(".wp-rename input").first.fill("船歌")
    s.click(".wp-rename .ui-b1")
    s(".wp-title", "船歌").wait_for()
    s.click(".wp-ph button", "删除这一类")  # 空的直接删
    s(".wp-cr", "船歌").wait_for(state="detached")


def test_small_actions_report_failure_and_keep_state(show):
    s = show("world")
    s.kind("历史")
    s.click(".wp-card .wp-cb", "断灯那一夜")
    s.fail_next("连不上本机的服务")
    s.click(".wp-v button", "上移")
    s(".ui-notice").wait_for()
    assert "连不上" in s.text(".ui-notice") and s.text(".wp-pos") == "3 / 3"
    s.click(".wp-v button", "上移")
    s.page.wait_for_function("document.querySelector('.wp-pos').textContent === '2 / 3'")
    assert s(".ui-notice").count() == 0


def test_events_for_the_rest_of_the_app(show):
    s = show("world")
    s.hero()
    s.click(".wp-oact button", "引用")
    assert '"ref":"person:1"' in s.log()
    s.click(".wp-chips .wp-ref", "没送到的旧货")
    assert 'go "line:1"' in s.log()
    s.click("[data-track='item:6']")
    s.click(".wp-quote")
    assert 'go ["read:1062",{"quote":' in s.log()
    # 从正文页「记为变化」过来：抽屉直接是填写，带着原文
    s.page.evaluate("window.__world.page.value.addChange('person:2', 'text:identity', '她把钥匙扔过来。')")
    s(".wp-af").wait_for()
    assert s.text(".wp-af .wp-quote") == "她把钥匙扔过来。"


def test_old_styles_change_nothing(ui_site):
    probe = """() => [".wp-cr", ".wp-cname", ".wp-ph", ".wp-title", ".wp-addt", ".ui-b1, .ui-lk"].map((q) => {
      const el = document.querySelector(q), cs = getComputedStyle(el), r = el.getBoundingClientRect();
      return [q, cs.color, cs.backgroundColor, cs.fontSize, cs.fontFamily, cs.borderRadius, Math.round(r.width), Math.round(r.height)];
    })"""
    seen = []
    for query in ["?scene=world", "?scene=world&old=1"]:
        g = ui_kit.Gallery(ui_site, PAGE, 1600, query)
        seen.append(g.page.evaluate(probe))
        g.close()
    assert seen[0] == seen[1]


# ---- 卷纲页 ----


@pytest.mark.parametrize(
    "scene", ["volume", "volume-many", "volume-gap", "volume-one", "volume-done", "volume-blank", "volume-empty"]
)
def test_volume_scenes_fit(show, scene):
    s = show(scene)
    s.clean(f"{scene}_一打开")
    if s(".vp-switch").count():
        s.click(".vp-switch")
        s(".vp-peek").wait_for()
        s.clean(f"{scene}_点开一张")
        s.click(".vp-switch")
        s.click(".rt-head .ui-lk", "整卷视图")
        s.clean(f"{scene}_整卷视图")


def test_volume_loading_and_error(show):
    assert "正在读取" in show("volume-loading")(".ui-state").inner_text(timeout=3000)
    e = show("volume-error")
    e.click(".ui-state .ui-lk")
    assert "retry" in e.log()


def test_volume_name_premise_and_ending(show):
    s = show("volume")
    s.click(".vp-pen")
    s(".vp-rename input").fill("")
    s.page.keyboard.press("Enter")  # 清空 = 没有名字
    s(".vp-volname", "未命名").wait_for()
    s.click(".vp-part--premise .ui-lk", "修改")
    area = s(".vp-part--premise textarea")
    area.fill("  ")
    assert s(".vp-part--premise .ui-edit button", "保存").is_disabled() and "缺少「本卷梗概」" in s.text(
        ".vp-part--premise .ui-edit__err"
    )
    s.clean("修改梗概")
    area.fill("新的梗概")
    s.fail_next("存不进去")
    s.click(".vp-part--premise .ui-edit button", "保存")
    s(".vp-part--premise .ui-edit__err").wait_for()
    assert area.input_value() == "新的梗概"
    s.click(".vp-part--premise .ui-edit button", "保存")
    area.wait_for(state="detached")
    assert s.text(".vp-part--premise .vp-text") == "新的梗概"
    # 完结条件可以清空；AI 写的标记，作者一改就没了
    assert s(".vp-part--ending .ui-kd--ai").count() == 1
    s.click(".vp-part--ending .ui-lk", "修改")
    s(".vp-part--ending textarea").fill("")
    s.click(".vp-part--ending .ui-edit button", "保存")
    s(".vp-part--ending .ui-lk", "写一句").wait_for()
    assert s(".vp-part--ending .ui-kd--ai").count() == 0


def test_volume_card_click_walks_the_map_then_opens(show):
    s = show("volume-many")
    # 一打开滑到正在写的那张
    assert ui_kit.inside(s(".vp-card.vp-cur").bounding_box(), s(".vp-scroll").bounding_box())
    s.click(".vp-pg >> nth=6")
    s.settle()
    s.settle()
    assert s(".rt-zone--on .rt-zone__name").inner_text() == "⑦没有结果的一张"
    assert ui_kit.inside(s(".rt-dot[data-step='c7-2']").bounding_box(), s(".rt-view").bounding_box())
    s.click("[data-cell='c7'] .vp-card")
    s(".vp-peek").wait_for()
    assert "未写，排了 4 章" in s.text(".vp-sum")
    s.click(".vp-step >> nth=1")
    assert 'go "step:c7-2"' in s.log()
    s.click(".vp-small .vp-card")
    assert 'go "stage:c7-a"' in s.log()
    # 前移：失败写原因，成功后还是看着这张
    s.fail_next("这张卡正在推演")
    s.click(".vp-peekhead button", "前移")
    s(".ui-notice").wait_for()
    s.click(".vp-peekhead button", "前移")
    s.page.wait_for_function("document.querySelector('.vp-no--big').textContent === '⑥'")
    assert "没有结果的一张" in s.text(".vp-peekname")
    s.click(".vp-peekhead button", "删除")
    assert 'remove-card {"ref":"card:c7"' in s.log()
    s.click(".vp-peekhead .ui-icon >> nth=-1")
    s(".rt-view").wait_for()


def test_volume_map_step_panel_is_readonly(show):
    s = show("volume")
    s.page.locator(".rt-dot[data-step='c2-4']").click()
    panel = s(".rt-panel")
    assert "第 4 步" in panel.inner_text()  # 卡内第几步，不是全卷第几步
    s.settle()
    s.g.shot("卷纲_点一步")
    panel.locator("button", has_text="前往修改").click()
    assert 'go "step:c2-4"' in s.log()
    s.click(".rt-panel__close")  # 开着的面板会盖住右边
    s.click(".rt-zone--empty .rt-zone__name")
    assert "接在第 ② 张后面" in s.text(".vp-raw")
    s.clean("点开未推演的")


def test_volume_merge_and_split(show):
    s = show("volume-many")
    s.click(".vp-cardsbar button", "合并视图")
    s.page.wait_for_timeout(700)
    s.clean("合并视图")
    gaps = s.page.evaluate("[...document.querySelectorAll('.vp-turn')].map((e) => e.getBoundingClientRect().width)")
    assert max(gaps) == 0
    assert s(".vp-flag").count() == 7
    s.click(".vp-cardsbar button", "拆分视图")
    s.page.wait_for_timeout(400)
    assert s(".vp-flag").count() == 0


def test_volume_whole_view_jumps_to_a_step(show):
    s = show("volume-many")
    s.click(".rt-head .ui-lk", "整卷视图")
    dot = s(".vp-wdot").nth(20)
    dot.hover()
    assert dot.locator(".vp-wtip").is_visible()
    dot.click()
    s(".rt-panel").wait_for()
    assert s(".vp-whole").count() == 0


def test_volume_line_card_on_the_strip(show):
    s = show("volume")
    s(".vp-cell .vp-line").nth(1).hover()
    card = s(".rt-linecard")
    card.wait_for()
    assert "旧货线" in card.inner_text()
    s.page.wait_for_timeout(1150)
    assert "rt-linecard--pin" in card.get_attribute("class")
    s.g.shot("卷纲_细路线卡")
    card.locator(".rt-linecard__name").click()
    assert 'go "line:l1"' in s.log()


def test_volume_next_step_new_card_and_demote(show):
    s = show("volume-empty")
    s.click(".vp-foot .ui-b1", "新建故事卡")
    assert "add-card" in s.log() and s(".vp-ghost").is_visible()
    d = show("volume-done")
    d.click(".vp-foot .ui-b1", "开下一卷")
    assert "add-volume" in d.log()
    d.click(".vp-foot .ui-b2", "写下一张故事卡")
    assert "add-card" in d.log()
    one = show("volume-one")
    one.click(".ui-head button", "撤销升级")
    one.fail_next("卷里已经有两张卡")
    one.click("dialog .ui-del")
    one("dialog .fm-warn").wait_for()
    one.click("dialog .ui-del")
    one("dialog").wait_for(state="detached")
    assert one(".ui-head button", "撤销升级").count() == 0
    assert show("volume")(".ui-head button", "撤销升级").count() == 0


# ---- 没存的字、确认、叫法 ----


def leave_and_return(s, name: str) -> None:
    """切到别的页（整页卸掉）再回来。"""
    for shown in ("false", "true"):
        s.page.evaluate(f"window.{name}.shown.value = {shown}")
        s.page.wait_for_timeout(60)


def test_world_forms_keep_their_text(show):
    s = show("world")
    s.kind("威胁")
    s.click(".wp-addt")
    s(".wp-new input").first.fill("写到一半的威胁")
    # 去看别的一类：那边的填写卡是空的；回来还开着，字还在
    s.kind("历史")
    s.click(".wp-addt")
    assert s(".wp-new input").first.input_value() == ""
    s.kind("威胁")
    assert s(".wp-new input").first.input_value() == "写到一半的威胁"
    leave_and_return(s, "__world")
    s.kind("威胁")
    assert s(".wp-new input").first.input_value() == "写到一半的威胁"
    assert s.page.evaluate("__hasDrafts()") is True
    s.click(".wp-new .ui-b2", "取消")
    assert s(".wp-new").count() == 0 and s.page.evaluate("__hasDrafts()") is False


def test_edits_never_land_on_another_entry_or_person(show):
    s = show("world")
    s.kind("地点")
    s.click("[data-card='entry:18'] .wp-cb")
    s.click(".wp-oact button", "修改")
    s(".wp-ef input").first.fill("改到一半的岛名")
    # 点纸外面、点别的目录：不会没反应，也不会丢字
    s.kind("历史")
    s.click(".wp-card .wp-cb >> nth=0")
    s.click(".wp-oact button", "修改")
    assert s(".wp-ef input").first.input_value() != "改到一半的岛名"
    s.kind("地点")
    s.click("[data-card='entry:18'] .wp-cb")
    assert s(".wp-ef input").first.input_value() == "改到一半的岛名"
    s.click(".wp-oact .ui-b1")
    s(".wp-on2", "改到一半的岛名").wait_for()
    assert "请求 saveEntry [18," in s.log()
    # 人物也一样
    s.hero()
    s.click(".wp-oact button", "修改")
    way = s(".wp-pe input").first
    way.fill("改到一半的名字")
    leave_and_return(s, "__world")
    s.hero()
    assert s(".wp-pe input").first.input_value() == "改到一半的名字"


def test_last_resort_row_shows_and_is_not_wiped_by_saving(show):
    s = show("world")
    s.hero()
    row = s(".wp-fld", "底牌")
    assert "半管没人知道的灯油" in row.inner_text()
    s.click(".wp-oact button", "修改")
    assert "半管没人知道的灯油" in s(".wp-pe").inner_text()
    s(".wp-pe input").first.fill("沈渡二")
    s.click(".wp-oact .ui-b1")
    s(".wp-pe").wait_for(state="detached")
    assert "半管没人知道的灯油" in s(".wp-fld", "底牌").inner_text()
    # 后端没给这一栏时：不显示，保存时也不替它交一个空的回去
    s.page.evaluate(
        "__world.state.world.people[1].texts = __world.state.world.people[1].texts.filter((t) => t.key !== 'last_resort')"
    )
    s.page.evaluate("__world.page.value.open('person:2')")
    s(".wp-pn", "罗姨").wait_for()
    assert s(".wp-fld", "底牌").count() == 0
    s.click(".wp-oact button", "修改")
    s(".wp-pe input").first.fill("罗姨二")
    s.click(".wp-oact .ui-b1")
    s(".wp-pe").wait_for(state="detached")
    sent = [line for line in s.log().split("\n") if line.startswith("请求 savePerson [2,")][-1]
    assert "last_resort" not in sent and '"key":"identity"' in sent


def test_good_and_bad_states_differ_by_more_than_colour(show):
    s = show("world")
    s.hero()
    mark = lambda text: s(".wp-pillb", text).locator(".ui-mk").evaluate("(e) => e.className + e.textContent")
    assert mark("左肩旧伤") != mark("夜里看得清")


def test_volume_text_stays_with_its_own_volume(show):
    s = show("volume")
    s.click(".vp-part--premise .ui-lk", "修改")
    s(".vp-part--premise textarea").fill("改到一半的梗概")
    # 换到另一卷：不能带过去；换回来还在
    s.page.evaluate("Object.assign(__volume.state.volume, { id: 'v2' })")
    s(".vp-part--premise textarea").wait_for(state="detached")
    s.page.evaluate("Object.assign(__volume.state.volume, { id: 'v1' })")
    assert s(".vp-part--premise textarea").input_value() == "改到一半的梗概"
    leave_and_return(s, "__volume")
    assert s(".vp-part--premise textarea").input_value() == "改到一半的梗概"


def test_merged_flags_do_not_overlap(show):
    s = show("volume-many")
    s.click(".vp-cardsbar button", "合并视图")
    s.page.wait_for_timeout(700)
    boxes = s.page.evaluate(
        "[...document.querySelectorAll('.vp-flag')].map((e) => { const r = e.getBoundingClientRect(); return [r.left, r.right]; })"
    )
    assert len(boxes) == 7
    assert all(a[1] <= b[0] + 0.5 for a, b in pairwise(boxes))


def test_volume_map_opens_at_the_current_step(show):
    s = show("volume-many")
    now = s(".rt-now")
    now.wait_for()
    s.settle()
    assert ui_kit.inside(now.locator("span").bounding_box(), s(".rt-view").bounding_box())
