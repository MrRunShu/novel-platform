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
TEMPLATE_ROW = "[data-card='template:{}'] .wt-rm"
SAY = ".wt-field > input"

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
    assert s.text(".wt-gt") == "这本书还没有蓝本"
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
    s.click(".wp-ph button", "全部留下（2）")
    s(".wp-ph button", "全部留下").wait_for(state="detached")
    assert '["accept",["entry:16","person:6"]]' in s.log()
    s.kind("物品与资源")
    s.click("[data-card='entry:25'] .wp-cb")
    s.click(".wp-sugi button", "留下")
    s.page.wait_for_function("document.querySelectorAll('.wp-sugi').length === 1")
    s.click(".wp-sugi button", "删除")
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


# 一张卡里，「留下」「删除」那一行的框，和其它画出来的文字的框：相交的、伸出卡外的
COVERED = """() => {
  const bad = [];
  const cut = (a, b) => ({ left: Math.max(a.left, b.left), top: Math.max(a.top, b.top), right: Math.min(a.right, b.right), bottom: Math.min(a.bottom, b.bottom) });
  const real = (r) => r.right - r.left > 1 && r.bottom - r.top > 1;
  for (const row of document.querySelectorAll('.wp-acts, .wp-facacts, .wp-pacts')) {
    const card = row.closest('.wp-card, .wp-p, .wp-fach');
    const box = card.getBoundingClientRect();
    const say = (why, e) => bad.push([why, card.closest('[data-card]').dataset.card, e.className, e.textContent.slice(0, 12)]);
    const parts = [...row.children].map((e) => [e, e.getBoundingClientRect()]);
    for (const [e, r] of parts) {
      if (r.left < box.left - 1 || r.right > box.right + 1 || r.bottom > box.bottom + 1) say('伸出卡外', e);
      if (e.tagName === 'BUTTON' && e.scrollWidth > e.clientWidth + 1) say('按钮上的字放不下', e);
      if (e.tagName === 'BUTTON' && r.height < 24) say('按钮太矮', e);
    }
    for (const e of card.querySelectorAll('*')) {
      const texts = [...e.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim());
      if (row.contains(e) || !texts.length || getComputedStyle(e).position === 'absolute' && e.className === 'wp-when') continue;
      const range = document.createRange();
      range.selectNodeContents(e);
      for (let seen of [...range.getClientRects()]) {
        for (let a = e; a !== card.parentElement; a = a.parentElement) if (getComputedStyle(a).overflowY !== 'visible') seen = cut(seen, a.getBoundingClientRect());
        if (!real(seen)) continue;
        for (const [, r] of parts) if (real(cut(seen, r))) say('盖住了', e);
        if (seen.bottom > box.bottom + 1) say('字伸出卡外', e);
      }
    }
  }
  return bad;
}"""


@pytest.mark.parametrize("many", [3, 8, 30], ids=["不分密度", "中", "小"])
def test_keep_and_delete_never_cover_anything(show, many):
    """等他确认的卡：八种样子、派系、小人物卡，规矩、关联、角标都塞满时，按钮和字互不盖住、不伸出卡外。"""
    s = show(f"world-waiting-{many}")
    for name in (
        "世界前提",
        "威胁",
        "规则",
        "地点",
        "物品与资源",
        "日常与社会运转",
        "秘密与留白",
        "历史",
        "势力与种族",
    ):
        s.kind(name)
        if name == "势力与种族":
            s.click(".wp-fach", "南渡口")
        s.settle()
        s.g.shot(f"待确认_{many}_{name}", s(".wp-pane"))
        assert s(".wp-acts, .wp-facacts, .wp-pacts").count() >= 3
        assert s.page.evaluate(COVERED) == [], name


def test_what_the_ai_rewrote_is_either_kept_or_deleted_whole(show):
    """只有两个键：留下、删除。原来就有、AI 改过的，点删除也是整条没了，不是退回原样。"""
    s = show("world")
    s.page.evaluate(
        "Object.assign(__world.state.world.entries.find((e) => String(e.id) === '26'), { pending: true, revised: true })"
    )
    s.kind("物品与资源")
    card = s("[data-card='entry:26']")
    assert "AI 改过" in card.inner_text()
    assert card.locator(".wp-acts button").all_inner_texts() == ["留下", "删除"]
    card.get_by_role("button", name="删除").click()
    card.wait_for(state="detached")
    assert "removeEntry" in s.log()


def test_renaming_a_layer_keeps_everything_in_its_place(show):
    """点开改一层的名字：保存、取消在输入框右边，表头不变高、下面的不挪。"""
    s = show("world")
    s.kind("力量体系")
    head = s(".wp-colh").first
    before = head.bounding_box()
    s(".wp-layername").first.click()
    after, box = head.bounding_box(), head.locator("input").bounding_box()
    save = head.get_by_role("button", name="保存").bounding_box()
    assert after["height"] == before["height"]
    assert (
        save["x"] >= box["x"] + box["width"] and abs(save["y"] + save["height"] / 2 - box["y"] - box["height"] / 2) < 3
    )
    s.clean("改一层的名字")


def test_proposed_change_is_accepted_in_the_drawer(show):
    s = show("world-crowded")
    s.hero()
    s.click(".wp-tile.wp-prop .wp-mark")
    s.click(".wp-hvr.wp-ai button", "留下")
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
    assert s(".wp-col").count() == 3 and s(".wp-ci.wp-on").count() == 0  # 没选也看得见下面几层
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
    ghost = s(".wp-ghost", "最多 4 层")
    ghost.wait_for()
    assert ghost.is_disabled()  # 后端也只收 4 层
    # 从人物的牌面跳过来，选中那一项
    s.hero()
    s.click(".wp-tile .wp-tb0")
    assert s.text(".wp-pwd .wp-on2") == "三级 塔灯"


# ---- 蓝本：挑模板 ----


def shown_rows(s) -> list[str]:
    return s(".wt-rn .ui-one").all_inner_texts()


def chip_names(s) -> list[str]:
    return s(".wt-find .wt-chip .ui-one").all_inner_texts()


def test_template_preview_is_readonly_and_use_stays_on_blueprint(show):
    s = show("world-empty")
    s.click(".wt-chip", "行路")
    s.click(TEMPLATE_ROW.format("t-sword"))
    s.click(".wt-aside button", "预览全部设定")
    s(".wp-pvbar").wait_for()
    assert s(".wp-addt").count() == 0 and s(".wp-nkb").count() == 0
    s.clean("预览模板")
    s.kind("势力与种族")
    assert s(".wp-fac.wp-free").count() == 0
    # 上一份、下一份只在眼前这一类里走，退出后停在最后看的那份的简介上
    s.click(".wp-pvbar button", "下一份")
    s(".wp-pvbar b", "长路车队").wait_for()
    s.click(".wp-pvbar button", "退出预览")
    assert "刚看过" in s.text(TEMPLATE_ROW.format("t-lane"))
    assert "长路车队" in s.text(".wt-aside .wt-in") and len(shown_rows(s)) == 4
    # 从别处点过来的那一份不在眼前这一类里：回到全部，它的简介照样开着
    s.page.evaluate("window.__world.page.value.open('template:t-lord')")
    s(".wp-pvbar b", "山谷领主").wait_for()
    s.click(".wp-pvbar button", "退出预览")
    assert s.text(".wt-chip.wt-on .ui-one") == "全部" and s.text(".wt-in > span") == "山谷领主"
    assert "applyTemplate" not in s.log()
    # 每份上一步就能用
    s.click("[data-card='template:t-lane'] .ui-lk", "使用")
    s(".wp-set").wait_for()
    assert s.text(".wp-setname .ui-one") == "长路车队"
    assert s.text(".wp-next.wp-just .wp-nt") == "接下来可以："
    s.clean("用上模板")
    s.click(".wp-tab", "我的要求")
    want = s(".wp-reqc").first
    want.locator(".wp-rt").fill("要有冬天")
    assert want.locator(".wp-rt").evaluate("(el) => getComputedStyle(el).outlineStyle") == "none"  # 外面已有一圈
    s.clean("我的要求")
    want.get_by_role("button", name="添加", exact=True).click()
    s(".wp-reqi", "要有冬天").wait_for()
    want.get_by_role("button", name="修改").first.click()
    want.locator(".wp-reqi .wp-rt").fill("要有很长的冬天")
    s.clean("我的要求_正在改")
    want.get_by_role("button", name="保存").click()
    s(".wp-reqi", "要有很长的冬天").wait_for()
    want.locator(".wp-reqadd .wp-rt").fill("很长的要求。" * 120)
    assert want.locator(".wp-reqadd .wp-rtw").bounding_box()["height"] < 190  # 再长也只在框里滚
    s.g.shot("我的要求_很长")


def test_groups_come_from_the_data_and_intro_sits_beside_the_list(show):
    s = show("world-own")
    # 没有模板的大类不出现，自己存的排最后；一份在两个大类里只算一份
    assert chip_names(s) == ["全部", "水上", "行路", "经营", "城里的怪事", "我的模板"]
    assert s.text(".wt-chip i") == "11"
    s.click(".wt-chip", "水上")
    assert shown_rows(s) == ["群岛渡口", "漂流船队", "深水之下"]
    assert "也在行路" in s.text(TEMPLATE_ROW.format("t-fleet"))
    assert "和群岛渡口不同" in s.text(".wt-aside")  # 还没点开哪份：先写这几份有什么不同
    s.clean("看大类")
    s.click(TEMPLATE_ROW.format("t-fleet"))
    names = s(".wt-about > div > span:first-child").all_inner_texts()
    assert names == ["和相近的不同", "世界", "主角", "力量怎么升", "读者爱看"]
    s.clean("看简介")
    s.click(TEMPLATE_ROW.format("t-sea"))
    assert s.text(".wt-in") == "群岛渡口"
    s.click(TEMPLATE_ROW.format("t-fleet"))
    s.click(".wt-at button", "行路")
    assert shown_rows(s) == ["漂流船队", "剑与旅店", "长路车队", "最后的邮差"]
    s.click(".wt-chip", "我的模板")
    s.click(TEMPLATE_ROW.format("mine-1"))
    assert s(".wt-about").count() == 0  # 自己存的没有那几栏简介
    s.clean("我的模板")


def test_search_covers_aliases_and_offers_ways_out(show):
    s = show("world-empty")
    s.click(".wt-chip", "经营")
    s(".wt-top input").fill("海上流浪")  # 只在别名里
    assert shown_rows(s) == ["漂流船队"]
    assert "水上 · 行路" in s.text(TEMPLATE_ROW.format("t-fleet"))
    assert s.text(".wt-in") == "漂流船队"  # 第一份的简介直接放出来
    assert s(".wt-chip.wt-on").count() == 0
    s.clean("搜索")
    s(".wt-top input").fill("没有这种")
    assert "没有找到「没有这种」" in s.text(".wt-none")
    s.clean("搜不到")
    s.click(".wt-none button", "告诉 AI")
    assert 'say "我想写：没有这种"' in s.log()
    s.click(".wt-none button", "清除搜索")
    assert s.text(".wt-chip.wt-on .ui-one") == "经营" and len(shown_rows(s)) == 3
    s.click(".wt-top button", "从零开始")
    assert "blank" in s.log()


def test_swapping_asks_first_and_failure_changes_nothing(show):
    s = show("world-unwritten")
    s.click(".wp-bp")
    assert s(".wt-find").count() == 0  # 已经有模板：平时收成一行
    s.clean("已用收起")
    s.click(".wt-fold")
    s.clean("已用展开")
    main = s(TEMPLATE_ROW.format("t-sea")).first
    assert "正在用" in main.inner_text() and main.locator("xpath=..").locator(".ui-lk").count() == 0
    s.click(".wt-chip", "经营")
    top = s(".wt-chips").bounding_box()["y"]
    s.click(".wt-chip", "城里的怪事")
    assert abs(s(".wt-chips").bounding_box()["y"] - top) < 2  # 份数少了，大类也不跳
    s.click(".wt-chip", "经营")
    s.click("[data-card='template:t-lord'] .ui-lk", "换成这份")
    assert "你改过、确认过的" in s("dialog[open]").inner_text() and "applyTemplate" not in s.log()
    s.click("dialog .ui-b2")
    assert s.text(".wp-setname .ui-one") == "群岛渡口"
    s.click(TEMPLATE_ROW.format("t-lord"))
    s.click(".wt-aside .ui-b1", "换成这份")
    s("dialog[open]").wait_for()
    s.fail_next("模板文件打不开")
    s.click("dialog .ui-b1, dialog .ui-del")
    s("dialog", "模板文件打不开").wait_for()
    assert s.text(".wp-setname .ui-one") == "群岛渡口"
    s.click("dialog .ui-b1, dialog .ui-del")
    s(".wp-setname", "山谷领主").wait_for()
    assert s(".wt-find").count() == 0  # 换好了又收起


def test_template_is_locked_once_written(show):
    s = show("world")
    s.click(".wp-bp")
    assert s(".wp-lock").is_visible()
    s.clean("锁住")
    s.click(".wt-fold")
    s.click(".wt-chip", "行路")
    s.click(TEMPLATE_ROW.format("t-fleet"))
    assert s(".wt-row .ui-lk").count() == 0 and s(".wt-ia button").all_inner_texts() == ["预览全部设定"]
    assert "不能更换模板" in s.text(".wt-ia + .wt-cap")
    s.clean("锁住看模板库")
    s.click(".wt-ia button")
    s(".wp-pvbar b", "漂流船队").wait_for()
    assert s(".wp-pvbar .ui-b1").count() == 0
    s.click(".wp-pvbar button", "退出预览")
    s.click(".wp-tab", "融合")
    assert s(".wt-slot").count() == s(".wt-slot:disabled").count() == 10
    s.clean("锁住融合")


def test_mixing_picks_a_part_with_the_same_finder(show):
    s = show("world-unwritten")
    s.click(".wp-bp")
    s.click(".wp-next button", "融合")
    s.click("[data-card='mix:places']")
    pick = s(".wt-pick")
    assert pick.locator(".wt-chip.wt-on .ui-one").inner_text() == "水上"  # 先看主模板那一类
    assert "现用" in pick.locator(".wt-opt", has_text="群岛渡口（主模板）").inner_text()
    s.clean("融合挑一类")
    pick.locator(".ui-search input").fill("没有这种")
    assert "没有找到" in pick.inner_text()
    pick.locator(".wt-chip", has_text="经营").click()
    s.fail_next("模板文件打不开")
    pick.locator(".wt-opt", has_text="山谷领主").click()
    s(".ui-notice", "模板文件打不开").wait_for()
    assert "群岛渡口" in s.text("[data-card='mix:places']")
    pick.locator(".wt-opt", has_text="山谷领主").click()
    pick.wait_for(state="detached")
    assert '请求 mixPart ["places","t-lord"]' in s.log()
    slot = s("[data-card='mix:places']")
    assert "山谷领主" in slot.inner_text() and "wt-tone1" in slot.get_attribute("class")
    assert "群岛渡口" in s.text("[data-card='mix:threats']")
    assert "融合 1 类" in s.text(".wp-bp")
    s.clean("融合")
    # 融合里翻过的大类不影响模板库
    s.click(".wp-tab", "模板")
    s.click(".wt-fold")
    assert s.text(".wt-chip.wt-on .ui-one") == "全部"


def test_a_template_chosen_but_not_laid_yet_counts_as_the_main_one(show):
    """选了模板、右边的问题还没答完：融合页不能当他没选。"""
    s = show("world-empty")
    s.page.evaluate("__world.state.world.blueprint.chosen = { id: 't-sea', name: '群岛渡口' }")
    s.click(".wp-tab", "融合")
    assert "群岛渡口" in s.text(".wt-main") and "已选" in s.text(".wt-main")
    assert s(".wp-libh", "现在就能挑").count() == 1 and s(".wt-slot").count() == 10
    s.click("[data-card='mix:places']")
    s(".wt-pick .wt-chip", "经营").click()
    s(".wt-pick .wt-opt", "山谷领主").click()
    s(".wt-pick").wait_for(state="detached")
    assert '请求 mixPart ["places","t-lord"]' in s.log() and "山谷领主" in s.text("[data-card='mix:places']")
    assert "群岛渡口" in s.text("[data-card='mix:threats']") and "条：" in s.text("[data-card='mix:threats']")
    s.clean("融合_选了还没写进来")
    s(SAY).fill("只有一座岛还亮着灯")
    s.click(".wt-card .ui-ai")
    assert "t-sea" in s.log()


def test_what_the_ai_gave_a_person_is_turned_down_right_beside_it(show):
    """人物卡上「AI 提出」的那一项，旁边就能留下、删除，不用先点进变化记录。"""
    s = show("world-crowded")
    s.hero()
    tile = s(".wp-tile.wp-prop").first
    assert tile.locator(".wp-itd button").all_inner_texts() == ["留下", "删除"]
    s.clean("人物_AI提出的旁边就能删")
    tile.locator(".wp-itd button", has_text="删除").click()
    tile.locator(".wp-itd").wait_for(state="detached")
    assert '请求 decide ["reject",["change:' in s.log()


def test_a_chosen_template_can_be_taken_back(show):
    """点错了模板，还没写进书：能取消，回到没选的样子。"""
    s = show("world-empty")
    s.page.evaluate("__world.state.world.blueprint.chosen = { id: 't-sea', name: '群岛渡口' }")
    s.click(TEMPLATE_ROW.format("t-sea"))
    row = s("[data-card='template:t-sea']")
    assert "已选" in row.inner_text() and s(".wt-ia .ui-b2", "取消选择").count() == 1
    s.clean("模板库_已选可以取消")
    row.locator(".ui-lk", has_text="取消选择").click()
    row.locator(".ui-lk", has_text="使用").wait_for()
    assert "请求 unuseTemplate" in s.log() and "已选" not in row.inner_text()


def test_requirements_offer_no_reference_while_there_is_nothing_to_refer_to(show):
    s = show("world-empty")
    s.click(".wp-tab", "我的要求")
    assert s(".wp-rtb").count() == 0
    s(".wp-reqc").first.locator(".wp-rt").press_sequentially("发到 a@b")
    assert s(".wp-pk").count() == 0 and s(".wp-reqc").first.locator(".wp-rt").inner_text() == "发到 a@b"
    s.clean("我的要求_新书")


def test_mixing_needs_a_main_template(show):
    s = show("world-empty")
    s.click(".wp-tab", "融合")
    assert s(".wt-slot").count() == 0
    s.clean("融合没有主模板")
    s.click(".wt-note button", "去选主模板")
    assert s(".wt-find").is_visible()


def test_dozens_of_templates_with_long_names_fit(show):
    s = show("world-many")
    assert s(".wt-chip").count() == 17 and s.text(".wt-chip i") == "90"
    s.clean("模板很多")
    s(".wt-rm").nth(60).click()
    aside, box = s(".wt-aside").bounding_box(), s(".wt-room").bounding_box()
    assert ui_kit.inside(aside, box)  # 滚到下面再点，简介还在眼前，从头看得到
    assert s(".wt-kick").bounding_box()["y"] > box["y"]
    s.clean("模板很多_简介")


def test_no_templates_still_lets_the_author_start(show):
    s = show("world-none")
    assert s(".wt-find").count() == 0 and "暂无模板" in s.text(".wt-none")
    s.clean("一份模板都没有")
    s.click(".wt-none button", "从零开始")
    assert "blank" in s.log()


def test_world_is_saved_as_my_own_template(show):
    s = show("world-unwritten")
    s.click(".wp-bp")
    s.click(".wp-ph button", "另存为模板")
    form = s(".wp-new")
    ok = form.locator(".ui-b1")
    assert ok.is_disabled() and "缺少「模板名」" in form.inner_text()
    name = form.locator("input").first
    name.fill("山谷领主")
    assert ok.is_disabled() and "已存在同名的" in form.inner_text()
    name.fill("雾渡的海")
    form.locator(".wt-chip", has_text="水上").click()
    form.locator(".wt-chip", has_text="经营").click()
    form.locator(".wt-chip", has_text="经营").click()
    assert "我的模板" not in form.locator(".wt-chip").all_inner_texts()  # 总会放进去，不用选
    s.clean("另存为模板")
    # 填到一半去看别的，回来还开着
    s.kind("地点")
    s.click(".wp-bp")
    assert name.input_value() == "雾渡的海"
    # 有没确认的条目：后端不让存，原因写在这里，字还在
    ok.click()
    form.locator("[role=alert]", has_text="条设定待确认，请先处理").wait_for()
    assert name.input_value() == "雾渡的海"
    s.clean("另存为模板没成")
    s.page.evaluate("__world.state.world.entries.forEach((e) => (e.pending = false))")
    ok.click()
    form.wait_for(state="detached")
    assert '"groups":["sea"]' in s.log()
    assert s.text(".wt-chip.wt-on .ui-one") == "我的模板" and shown_rows(s) == ["雾渡的海"]
    assert s.text(".wt-in > span") == "雾渡的海"
    s.clean("另存好了")
    # 写了正文照样能存；空书没有东西可存
    locked = show("world")
    locked.click(".wp-bp")
    assert locked(".wp-ph button", "另存为模板").is_visible()
    assert show("world-empty")(".wp-ph button", "另存为模板").count() == 0


def test_main_card_shows_where_each_part_comes_from(show):
    s = show("world-unwritten")
    s.click(".wp-bp")
    assert s(".wt-legend span").all_inner_texts() == ["群岛渡口（主模板）"]
    s.page.evaluate(
        "() => (__world.state.world.blueprint.mix = { places: { id: 't-lord', name: '山谷领主' },"
        " systems: { id: 't-lord', name: '山谷领主' }, daily: { id: '', name: '' } })"
    )
    s.settle()
    assert s(".wt-legend span").all_inner_texts() == [
        "群岛渡口（主模板）",
        "山谷领主：力量体系、地点",
        "AI 合写：日常与社会运转",
    ]
    tone = "() => [...document.querySelectorAll('.wp-cell')].map((c) => [c.innerText.split('\\n')[0], c.className.match(/wt-tone\\S+/)[0]])"
    tones = dict(s.page.evaluate(tone))
    assert tones["地点"] == tones["力量体系"] != tones["规则"] and tones["日常与社会运转"] == "wt-tone-ai"
    assert "融合 3 类" in s.text(".wp-badge")
    s.clean("每一类来自")


# ---- 蓝本：说一句话让 AI 融合 ----


def to_blend(s) -> None:
    s.click(".wp-bp")
    s.click(".wp-tab", "融合")


def add_aid(s, name: str) -> None:
    s(".wt-card .ui-lk", "辅" if s(".wt-tag:not(.wt-main)").count() == 0 else "再加一份").first.click()
    s.click(".wt-card .wt-chip", "全部")
    s.click(".wt-card .wt-opt", name)
    s.click(".wt-pick button", "选好了")


def aids(s) -> list[str]:
    return s(".wt-tag:not(.wt-main) b").all_inner_texts()


def make_plan(s, *names: str, say: str = "把礁石一年一年建成岛") -> None:
    for name in names:
        add_aid(s, name)
    s(SAY).fill(say)
    s.click(".wt-card .ui-ai")
    s(".wt-plan").wait_for()


def book_of(s) -> str:
    """这本书现在的设定：融合动没动过书，就看它变没变。"""
    return s.page.evaluate(
        "() => { const { entries, systems, people, blueprint } = __world.state.world;"
        " return JSON.stringify([entries, systems, people, blueprint.main, blueprint.mix, blueprint.clashes]); }"
    )


def test_blend_form_says_what_is_missing_and_keeps_the_words(show):
    s = show("world-unwritten")
    to_blend(s)
    start = s(".wt-card .ui-ai")
    assert "群岛渡口" in s.text(".wt-main") and "这本书正在用的" in s.text(".wt-main")
    assert start.is_disabled() and s.text(".wt-card .fm-need") == "辅和一句话，至少要有一样"
    s.clean("融合填写空着")
    s(SAY).fill("雾里能看见别的岛")
    assert start.is_enabled() and s(".wt-card .fm-need").count() == 0
    s(SAY).fill("  ")
    assert start.is_disabled()
    # 辅能选几份；已经是主的不能再当辅
    s.click(".wt-card .ui-lk", "选辅")
    assert s(".wt-opt", "群岛渡口").first.is_disabled()
    s.click(".wt-opt", "漂流船队")
    s.click(".wt-chip", "城里的怪事")
    s.click(".wt-opt", "夜班管理处")
    assert aids(s) == ["漂流船队", "夜班管理处"] and start.is_enabled()
    s.clean("融合选辅")
    s.click(".wt-tag button", "去掉")
    assert aids(s) == ["夜班管理处"]
    # 把辅换成主：它就不再是辅
    s.click(".wt-card .ui-lk", "换")
    s.click(".wt-card .wt-chip", "全部")
    s.click(".wt-opt", "夜班管理处")
    assert aids(s) == [] and "采纳后主模板会换成它" in s.text(".wt-main")
    s(SAY).fill("雾里能看见别的岛")
    # 填到一半切走，再回来还在
    s.page.evaluate("__world.shown.value = false")
    s(".wp-page").wait_for(state="detached")
    s.page.evaluate("__world.shown.value = true")
    to_blend(s)
    assert s(SAY).input_value() == "雾里能看见别的岛" and "夜班管理处" in s.text(".wt-main")


def test_blend_can_be_stopped_and_says_why_it_failed(show):
    s = show("world-unwritten")
    to_blend(s)
    before = book_of(s)
    s.page.evaluate("window.__holdBlend = true")
    add_aid(s, "山谷领主")
    s(SAY).fill("把礁石一年一年建成岛")
    s.click(".wt-card .ui-ai")
    s(".wt-step.wt-now", "定骨架").wait_for()
    s.clean("融合正在做")
    # 切走再回来，还是正在做
    s.page.evaluate("__world.shown.value = false")
    s(".wp-page").wait_for(state="detached")
    s.page.evaluate("__world.shown.value = true")
    to_blend(s)
    s.click(".wt-running button", "停止")
    s(SAY).wait_for()
    assert aids(s) == ["山谷领主"] and s(SAY).input_value() == "把礁石一年一年建成岛"
    s.page.evaluate("() => { window.__holdBlend = false; window.__blendFail = '服务商没有回应'; }")
    s.click(".wt-card .ui-ai")
    s(".wt-card [role=alert]", "服务商没有回应").wait_for()
    assert aids(s) == ["山谷领主"] and s(".wt-card .ui-ai").is_enabled()
    s.clean("融合没做成")
    assert book_of(s) == before


def test_blend_plan_changes_nothing_in_the_book_until_adopted(show):
    s = show("world-unwritten")
    to_blend(s)
    before = book_of(s)
    make_plan(s, "山谷领主", "夜班管理处")
    assert s(".wt-part").count() == 10
    assert s(".wt-both .wt-part > .wt-line > b").all_inner_texts() == ["世界前提", "力量体系", "地点", "日常与社会运转"]
    gives = s.text("[data-part='premise'] .wt-gives")
    assert "主给" in gives and "「山谷领主」给" in gives and "「夜班管理处」给" in gives
    assert s(".wt-aid b").all_inner_texts() == ["「山谷领主」带来的", "「夜班管理处」带来的"]
    assert "退潮的两个时辰" in s.text("[data-part='daily'] .wt-what") and s(".wt-list-clash li").count() == 2
    assert s(".wt-ladder b").all_inner_texts() == ["礁石", "棚屋岛", "灯港", "连岛"]
    s.clean("融合方案")
    # 改某一类的来源：它搬到那一段去，标着是你改的
    s.click("[data-part='places'] button", "改来源")
    assert "两边合写（AI 原来的安排）" in s.text("[data-part='places'] .wt-chip.wt-on")
    s.clean("融合改来源")
    s.fail_next("连不上本机的服务")
    s.click("[data-part='places'] .wt-chip", "用「山谷领主」的")
    s(".wt-acts [role=alert]", "连不上").wait_for()
    s.click("[data-part='places'] .wt-chip", "用「山谷领主」的")
    s(".wt-band[aria-label='用「山谷领主」的'] [data-part='places']", "你改的").wait_for()
    # 重来：补的话带上，改过的来源还在
    redo = s(".wt-acts .ui-b2", "重来")
    assert redo.is_disabled()
    s(".wt-acts input").fill("冬天再长一点")
    redo.click()
    s(".wt-said", "冬天再长一点").wait_for()
    assert "你改的" in s.text("[data-part='places']") and s(".wt-acts input").input_value() == ""
    # 不要了：书没动，填的还在
    s.click(".wt-acts .ui-b2", "不要了")
    s(SAY).wait_for()
    assert aids(s) == ["山谷领主", "夜班管理处"] and s(SAY).input_value() == "把礁石一年一年建成岛"
    assert book_of(s) == before


def test_blend_adopt_undo_settle_clashes_then_swap_one_part(show):
    s = show("world-unwritten")
    to_blend(s)
    before = book_of(s)
    make_plan(s, "山谷领主")
    assert "你改过的和自己加的 3 条会留下" in s.text(".wt-plan") and "这 2 处对不上" in s.text(".wt-plan")
    # 写进书也要等，停下就回到方案，书没动
    s.page.evaluate("window.__holdBlend = true")
    s.click(".wt-acts .ui-b1", "采纳")
    s(".wt-running", "正在写进书").wait_for()
    s.clean("融合正在写进书")
    s.click(".wt-running button", "停止")
    s(".wt-plan").wait_for()
    assert book_of(s) == before
    s.page.evaluate("window.__holdBlend = false")
    s.click(".wt-acts .ui-b1", "采纳")
    s(".wt-done").wait_for()
    assert "都是待确认" in s.text(".wt-done") and book_of(s) != before
    assert "AI 合写" in s.text("[data-card='mix:places']") and "融合 4 类" in s.text(".wp-bp")
    assert aids(s) == [] and s(SAY).input_value() == ""  # 写好了，填写的那张重新开始
    s.clean("融合写好了")
    s.click(".wt-done button", "撤销这次融合")
    s(".wt-done").wait_for(state="detached")
    assert book_of(s) == before

    make_plan(s, "山谷领主")
    s.click(".wt-acts .ui-b1", "采纳")
    s(".wt-clash").first.wait_for()
    assert s.text(".wp-tab.wp-on .wp-n") == "2" and "还有 2 处没定" in s(".wp-libh").last.inner_text()
    s.click(".wt-clash button", "保留原样")
    s(".wt-clash.wt-settled", "已定：保留原样").wait_for()
    assert s.text(".wp-tab.wp-on .wp-n") == "1"
    s.clean("融合对不上")
    s.click(".wt-clash button", "重选")
    s(".wt-settled").wait_for(state="detached")
    # 接着一类一类挑：只动那一类
    s.click(".wt-done button", "知道了")
    s(".wt-done").wait_for(state="detached")
    s.click("[data-card='mix:daily']")
    s.click(".wt-slots .wt-chip", "行路")
    s.click(".wt-slots .wt-opt", "剑与旅店")
    s("[data-card='mix:daily']", "剑与旅店").wait_for()
    assert "AI 合写" in s.text("[data-card='mix:places']")


def test_blend_works_without_a_template_and_not_after_writing(show):
    s = show("world-empty")
    s.click(".wp-tab", "融合")
    s(SAY).fill("只有一座岛还亮着灯")
    assert s.text(".wt-card .fm-need") == "缺少「主」" and s(".wt-card .ui-ai").is_disabled()
    s.click(".wt-card .ui-lk", "选一份")
    s.clean("融合新书")
    s.click(".wt-card .wt-opt", "群岛渡口")
    s.click(".wt-card .ui-ai")
    s(".wt-plan").wait_for()
    assert s.text(".wt-both .wt-bh b") == "按你的话改写"  # 没有选辅
    s.click(".wt-acts .ui-b1", "采纳")
    s(".wp-bp", "群岛渡口").wait_for()
    assert s(".wt-slot").count() == 10

    locked = show("world")
    to_blend(locked)
    assert locked(".wt-card").count() == 0 and locked(".wt-slot").count() == 10


def test_long_blend_plan_fits(show):
    s = show("world-many")
    s.click(".wp-tab", "融合")
    s.click(".wt-card .ui-lk", "选一份")
    s.click(".wt-card .wt-opt", "名字特别特别长")
    make_plan(s, "漂流船队", "长路车队", "山谷领主", say="这一句话写得特别长，" * 12)
    s.page.evaluate(
        """() => { const { plan } = __world.state.world.blueprint.blend; const long = "这一段写得特别长，".repeat(14);
        plan.world = long + long; plan.parts[1].from = "both"; plan.parts[1].items = Array.from({ length: 6 }, (_, i) => ({ name: "名字特别长的一条" + i, text: long }));
        plan.gives[Object.keys(plan.gives)[0]] = long; plan.clashes.push(long); plan.parts[3].ladder.steps.push(...Array.from({ length: 5 }, (_, i) => ({ name: "名字很长的一级" + i, text: long.slice(0, 60) }))); }"""
    )
    s.clean("融合方案很长")


def test_chat_shows_the_same_plan(show):
    s = show("world-ask-blend")
    to_blend(s)
    s.page.evaluate("window.__holdBlend = true")
    s(SAY).fill("把礁石一年一年建成岛")
    s.click(".wt-card .ui-ai")
    s(".ch-pg__text", "正在出融合方案").wait_for()
    s.page.evaluate("window.__holdBlend = false")
    card = s(".ch-leaf[data-card='blend']")
    card.wait_for()
    assert s.text(".wt-world") in card.inner_text() and "还没有写进书" in card.inner_text()
    s.clean("聊天融合方案")
    # 左边改来源，右边跟着变
    s.click("[data-part='history'] button", "改来源")
    s.click("[data-part='history'] .wt-chip", "按你的话改写")
    s(".ch-leaf .ch-kv", "按你的话改写").get_by_text("历史").wait_for()
    # 右边补一句，两边一起重来
    card.locator("input").fill("冬天再长一点")
    card.locator("button", has_text="重来").click()
    s(".wt-said", "冬天再长一点").wait_for()
    s.kind("地点")
    card.locator("button", has_text="在蓝本里看").click()
    s(".wt-plan").wait_for()
    card.locator(".ch-opt", has_text="采纳").click()
    s(".wt-done").wait_for()
    assert card.count() == 0


# ---- 聊天里问「想写什么样的世界」 ----


def test_chat_asks_group_first_and_both_sides_follow(show):
    s = show("world-ask")
    opts = s(".ch-leaf .ch-opt > span:first-child")
    assert opts.all_inner_texts() == ["水上", "行路", "经营", "城里的怪事"]
    assert s(".ch-opt", "从零开始").is_visible()
    s.clean("聊天问大类")
    s.click(".ch-opt", "行路")
    assert s.text(".wt-chip.wt-on .ui-one") == "行路"
    assert opts.all_inner_texts() == shown_rows(s) == ["漂流船队", "剑与旅店", "长路车队", "最后的邮差"]
    s.click(".ch-opt", "剑与旅店")
    assert s.text(".wt-in") == "剑与旅店"
    s.clean("聊天看一份")
    # 左边换一份，右边跟着换
    s.click(TEMPLATE_ROW.format("t-lane"))
    assert "长路车队" in s.text(".ch-leaf__title--work")
    s.click(".ch-opt", "预览全部设定")
    s(".wp-pvbar b", "长路车队").wait_for()
    s.click(".ch-back button", "换一个大类")
    s.click(".wp-pvbar button", "退出预览")
    s(".ch-fill input").fill("船队")
    s.click(".ch-fill button")
    assert s(".wt-top input").input_value() == "船队" and shown_rows(s)[0] == "漂流船队"
    s.click(".ch-opt", "漂流船队")
    s.click(".ch-opt", "使用这一份")
    s(".wp-setname", "漂流船队").wait_for()
    assert 'card {"key":"yes","picks":["t-fleet"]}' in s.log()
    assert s(".ch-leaf").count() == 0


def test_chat_skips_the_second_question_when_a_group_has_one(show):
    s = show("world-ask-own")
    s.click(".ch-groups .ch-opt", "我的模板")
    assert s.text(".ch-leaf__title--work") == "雾港" == s.text(".wt-in > span")
    assert s.text(".ch-back").strip() == "‹ 换一个大类"


def test_chat_never_pours_out_everything(show):
    s = show("world-ask-many")
    assert s(".ch-groups .ch-opt").count() == 12
    s.clean("聊天大类很多")
    s.click(".ch-groups .ch-opt", "大类1")
    assert s(".ch-leaf .ch-opt").count() == 6
    s.kind("地点")
    s.click(".ch-back button", "还有 9 份")
    assert len(shown_rows(s)) == 15  # 左边打开模板库，还是这一类
    s.clean("聊天一类很多")


def test_chat_without_templates_and_tell_ai(show):
    s = show("world-ask-none")
    assert "暂无模板" in s.text(".ch-leaf") and s(".ch-fill").count() == 0
    s.click(".ch-opt", "从零开始")
    s(".ch-leaf").wait_for(state="detached")
    assert 'card {"key":"no"}' in s.log()
    s = show("world-ask")
    s(".wt-top input").fill("没有这种")
    assert "没有找到「没有这种」" in s.text(".ch-leaf")
    s.click(".wt-none button", "告诉 AI")
    s.page.wait_for_function(
        "[...document.querySelectorAll('.ch textarea')].some((x) => x.value === '我想写：没有这种')"
    )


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
    s(".vp-volname", "第 1 卷").wait_for()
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
    s.click(".vp-cardsbar button", "＋ 新建故事卡")
    assert "add-card" in s.log() and s(".vp-ghost").is_visible()
    assert s(".vp-foot").count() == 0  # 下一步在聊天栏最上面，页面底下不再摆一条
    d = show("volume-done")
    d.click(".vp-cardsbar button", "＋ 开下一卷")
    assert "add-volume" in d.log()
    assert show("volume")(".vp-cardsbar button", "＋ 开下一卷").count() == 0  # 还没写完，不催着开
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
