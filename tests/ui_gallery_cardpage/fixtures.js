// 故事卡页演示页用的写死的数据。不进正式软件。形状就是 CardPage 各个 props 注释里写的。
import { LINES } from "../ui_gallery/fixtures.js";

export { LINES };

const step = (id, stageId, event, choice, ok, text, more = {}) => ({
  id, stageId, event, choice, options: [], result: { ok, text, tone: null, extra: "" }, lineId: "", extraLineIds: [], lineBy: "ai", written: true, refs: [], ...more,
});

// 和画布「一打开」同一个场景：4 张阶段卡、15 步、20 章，写到第 14 章
export function mainCard() {
  const stages = [
    { id: "z1", name: "身无分文", intro: "在异世界站住脚。登记费都交不起，只能先去工地搬砖。", leadIn: "", by: "author" },
    { id: "z2", name: "问题队友", intro: "凑一支能打的队伍。来应征的一个比一个怪：惠惠一天只能放一次魔法，达克妮丝挥剑打不中人。和真一个都不想要，结果一个都没甩掉。", leadIn: "阿克娅被吞", by: "ai" },
    { id: "z3", name: "想躺平", intro: "有钱了，不想再拼命。抓高丽菜赚了一大笔，和真想靠日本的知识做点小生意，过清闲日子。可是镇上的怪事越来越多，他想躲也躲不开。", leadIn: "", by: "ai" },
    { id: "z4", name: "魔王军干部", intro: "对付干部。", leadIn: "干部找上门", by: "ai" },
  ];
  const steps = [
    step("s1", "z1", "登记费交不起，被公会拒之门外", "去工地干两星期", true, "攒够买短剑的钱了", { options: ["让阿克娅去讨钱", "职业最弱，买不起装备"] }),
    step("s2", "z1", "去打蟾蜍，阿克娅被吞", "硬着头皮砍下去", true, "救回来了，报酬刚够吃饭"),
    step("s3", "z1", "", "贴告示招队友", true, "招到了上级职业", { options: ["一个人接着干"] }),
    step("s4", "z2", "想甩掉惠惠，她当街喊话要挟", "只好收下", true, "惠惠不闹了", { lineId: "l5" }),
    step("s5", "z2", "觉得拿命换钱不划算，达克妮丝却来应征", "赶紧婉拒", false, "没拒掉，她更来劲了"),
    step("s6", "z2", "拿「打魔王很危险」吓她，她反而更兴奋", "认了", true, "队伍凑齐了", { options: ["连夜跑路"] }),
    step("s7", "z2", "高丽菜飞来了，全镇都去抓", "跟着抓", true, "赚了一大笔", { result: { ok: true, text: "赚了一大笔", tone: "good", extra: "学会了偷窃" } }),
    step("s8", "z3", "打算靠日本知识赚钱，留着吗？", "先开个小摊", false, "本钱赔光了", { lineId: "l2" }),
    step("s9", "z3", "去墓地练级，遇上好人巫妖维兹", "放过她", true, "放走了维兹", { lineId: "l1", lineBy: "review", options: ["当场净化"] }),
    step("s10", "z3", "想接点简单任务，干部却住进古城，简单任务没了", "先观望", false, "任务越来越少", { lineId: "l1" }),
    step("s11", "z3", "惠惠天天去轰古城，干部找上门，对达克妮丝放了诅咒", "去找干部算账", true, "诅咒被阿克娅顺手解了", { lineId: "l1", result: { ok: true, text: "诅咒被阿克娅顺手解了", tone: "bad", extra: "干部记了仇" } }),
    step("s12", "z4", "把阿克娅关进铁笼净化湖水，御剑以为他虐待女神，要决斗", "先偷剑再卖掉", true, "把御剑打发走了", { lineId: "l3", written: false }),
    step("s13", "z4", "干部又来，不死骑士追阿克娅", "引出城", true, "不死骑士全跟来了", { lineId: "l1", written: false }),
    step("s14", "z4", "干部怕水", "让阿克娅放洪水", true, "打赢了，城墙也冲垮了", { lineId: "l1", written: false, outOfDate: false }),
    step("s15", "z4", "讨伐赏金三亿，赔偿三亿四千万", "认账", false, "欠下三亿四千万", { lineId: "l2", written: false }),
  ];
  const titles = ["转生", "女神跟来了", "工地", "蟾蜍", "只会爆裂魔法", "女骑士来应征", "凑齐了", "高丽菜", "小摊", "墓地的巫妖", "古城", "每天一发", "诅咒", "湖里的女神", "魔剑勇者", "不死骑士", "没有剑的王牌", "洪水", "偷到干部的头", "三亿四千万"];
  const owner = ["s1", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s10", "s11", "s12", "s12", "s13", "s14", "s14", "s14", "s15"];
  const chapters = titles.map((title, i) => ({
    id: "c" + (i + 1), no: i + 1, title, status: i < 14 ? "done" : "none", words: i < 14 ? 2300 : 0, stepIds: [owner[i]], outOfDate: false,
    story: i === 4 ? "惠惠来应征，一发魔法把蟾蜍全炸飞，自己也当场倒下。和真想赶她走，她当街大喊，路人越围越多，他只好收下。"
      : i === 14 ? "把阿克娅关进铁笼净化湖水，御剑以为他虐待女神，要决斗。" : "这一章讲" + title + "。",
  }));
  return {
    next: { kind: "write", label: "写第 15 章", text: "写「欠债三亿的冒险者」的第 15 章" },
    card: { id: "k1", name: "欠债三亿的冒险者", bookName: "为美好的世界献上祝福！", phase: "writing", prevId: "", nextId: "k2", canPromote: true, origin: "身无分文，连冒险者登记费都交不起。",
      premise: "和真死后把嘲笑他的女神阿克娅一起拖进异世界，想像打游戏一样冒险，结果队友全是问题人物；一路靠运气和小聪明凑合，最后打赢了魔王军干部，却欠下三亿四千万。",
      settings: [{ ref: "person:e1", head: "人物", name: "和真" }, { ref: "person:e2", head: "人物", name: "阿克娅" }, { ref: "entry:e3", head: "地点", name: "阿克塞尔" }, { ref: "entry:e4", head: "规则", name: "冒险者卡" }] },
    cards: [{ id: "k1", name: "欠债三亿的冒险者", phase: "writing" }, { id: "k2", name: "故事二", phase: "empty" }, { id: "k3", name: "一张名字特别特别特别特别特别特别特别特别长的故事卡", phase: "review" }],
    stages, steps, chapters, lines: LINES, run: null, draft: null, chapterDetail: null, inbox: mainInbox(),
    settingOptions: [{ ref: "person:e5", head: "人物", name: "惠惠" }, { ref: "person:e6", head: "人物", name: "达克妮丝" }, { ref: "entry:e7", head: "道具", name: "魔王军戒指" }, ...Array.from({ length: 12 }, (_, i) => ({ ref: "entry:x" + i, head: "设定", name: "第 " + (i + 1) + " 条设定" }))],
  };
}

// 待处理：和聊天的 cards 同一份形状（接线对照第 3 条）
export function mainInbox() {
  return [
    { id: "i1", kind: "decision", type: "question", title: "第 8 步没有变故，留着吗？", body: "「打算靠日本知识赚钱」", link: "step:s8", options: [{ key: "keep", text: "留着" }, { key: "drop", text: "去掉" }] },
    { id: "i2", kind: "decision", type: "proposal", title: "第 9 步「来的是好人巫妖维兹」可能属于魔王军线", body: "由审核推断，确认后归入", link: "step:s9", yes: "归入" },
    { id: "i3", kind: "issue", type: "proposal", title: "第 14 步靠「干部怕水」打赢，前面没有交代过他怕水。", body: "第 14 步 · 点击定位", link: "step:s14", yes: "解决", more: [{ key: "line", text: "留作故事线" }] },
    { id: "i4", kind: "new", type: "batch",
      groups: [{ kind: "setting", items: [{ id: "p1", name: "窃盗", text: "第 6 步", link: "entry:e20" }, { id: "p2", name: "飞行高丽菜", text: "第 7 步", link: "entry:e21" }] }, { kind: "person", items: [{ id: "p3", name: "维兹", text: "第 9 步" }] }] },
    { id: "i5", kind: "error", type: "error", title: "第 15 章生成中断：AI 额度已用完，已生成的 1200 字已保留。", link: "chapter:c15", no: "手动处理" },
    { id: "i6", kind: "tip", type: "proposal", title: "第 5 步和第 6 步的结果很像，可以让其中一步未达成。", body: "来自审核 · 可选", link: "step:s5", yes: "按此建议重新推演" },
  ];
}

// 空白卡
export function blankCard() {
  const m = mainCard();
  return { ...m, next: { kind: "stage", label: "定阶段卡", text: "定「故事二」的阶段卡，这一段要办成什么" }, card: { ...m.card, id: "k2", name: "", label: "故事二", premise: "", settings: [], phase: "empty", prevId: "k1", nextId: "", canPromote: false, origin: "" }, stages: [], steps: [], chapters: [], inbox: [] };
}

// 推完了、还没分章、整张等确认
export function reviewCard() {
  const m = mainCard();
  m.steps.forEach((s) => Object.assign(s, { written: null, unconfirmed: true }));
  m.stages[2].rewritten = ["name", "intro"];
  m.stages[3].needsCheck = true;
  return { ...m, next: { kind: "chapter", label: "定第 1 章", text: "定「欠债三亿的冒险者」的第 1 章写什么" }, card: { ...m.card, phase: "review", canPromote: true }, chapters: [] };
}

export const DRAFT_PREMISE = "欠了一身债，冬天镇上又没有简单任务，和真只好去抓雪精灵，结果惊动了冬将军，被一刀砍了，又让阿克娅拉了回来。马厩冷得睡不着，他们接下一栋闹鬼房子的除灵委托，最后白住了进去。安顿下来以后，和真想偷偷发一笔财，一个人摸进新迷宫，阿克娅却跟了来。";

export function draftStages(n = 3) {
  const all = [
    { id: "d1", name: "还债过冬", intro: "靠接活还债", estChapters: 3, steps: [
      step("ds1", "d1", "冬天来了，镇上没有简单任务可接", "去抓雪精灵", true, "抓到了好几只", { result: { ok: true, text: "抓到了好几只", tone: "bad", extra: "惊动了冬将军" } }),
      step("ds2", "d1", "冬将军拔刀拦在路上", "跪下求饶", false, "和真被一刀砍了"),
      step("ds3", "d1", "", "让阿克娅复活", true, "又被拉了回来"),
    ] },
    { id: "d2", name: "闹鬼的房子", intro: "找个能过冬的住处", estChapters: 3, steps: [
      step("ds4", "d2", "马厩冷得睡不着", "接下除灵委托", true, "白住进了大房子"),
    ] },
    { id: "d3", name: "一个人的迷宫", intro: "想偷偷发一笔财", estChapters: 2, steps: [
      step("ds5", "d3", "听说有个没人去过的新迷宫", "一个人摸进去", false, "阿克娅跟了来"),
    ] },
  ];
  all.forEach((g) => g.steps.forEach((x) => (x.written = null)));
  return all.slice(0, n);
}

export function chapterDetail(kind = "half", chapterId = "c15") {
  const base = {
    chapterId,
    text: "（示例正文。这里是第 15 章「魔剑勇者」的正文，出自第 12 步：把阿克娅关进铁笼净化湖水，御剑以为他虐待女神，要决斗。）\n\n湖水清得能看见底。阿克娅蹲在铁笼里，一边哭一边净化，哭声隔着半个湖都听得见。\n\n「喂，那边的！你对女神大人做了什么！」",
    interrupted: kind === "half",
    process: { phase: null, interrupted: kind === "half", seconds: 126, thought: ["决斗怎么打：正面打，和真一招都接不住。能赢的办法只有「窃盗」，留到御剑出剑的那一下才用。", "御剑为什么找上门：他看见阿克娅在铁笼里，以为她被虐待。", "停在哪：御剑拔剑，和真说「可以，不过先讲好规矩」。"], wrote: kind === "half" ? "" : "分 4 段写完，约 2,300 字。",
      found: kind === "half" ? [] : ["和第 14 章对不上：湖水那时已经净化干净，这里又写成浑的。", "御剑对阿克娅的称呼，前面是「女神大人」，这里有一处写成名字。"],
      changed: kind === "half" ? [] : [{ before: "湖水还是浑的", after: "湖水已经清了" }, { before: "「阿克娅！」", after: "「女神大人！」" }, { before: "空气仿佛凝固了。", after: "没有人说话。" }] },
    needs: [{ ref: "person:e1", head: "人物", name: "和真" }, { ref: "person:e2", head: "人物", name: "阿克娅" }, { ref: "person:e8", head: "人物", name: "御剑响夜" }, { ref: "entry:e9", head: "道具", name: "魔剑格拉姆" }],
    withheld: [{ ref: "person:e10", head: "人物", name: "贝尔迪亚" }],
    techniques: kind === "half" ? [] : [{ name: "先让读者看到误会，再让人物撞上", how: "前两段只写御剑看见了什么，不解释。等他开口指责，读者已经知道他错在哪。" }, { name: "一场打斗只写一个决定", how: "不写招式来回。只写和真决定什么时候出手。" }, { name: "旧章只有名字的技巧", how: "" }],
    materials: [{ label: "故事卡", text: "欠债三亿的冒险者：卡纲", link: "card" }, { label: "这一段", text: "④ 魔王军干部：阶段介绍、第 12 步", link: "stage:z4" }, { label: "剧情路线图", text: "第 1–12 步的选择和结果", link: "route" }, { label: "前文", text: "第 14 章「湖里的女神」的结尾", link: "chapter:c14" }, { label: "人物", text: "和真、阿克娅、御剑响夜（到这一章为止的样子）", link: "" }],
  };
  if (kind === "thinking") return { ...base, text: "", interrupted: false, process: { ...base.process, phase: "thinking", interrupted: false, wrote: "", found: [], changed: [] } };
  if (kind === "checking") return { ...base, interrupted: false, process: { ...base.process, phase: "checking", interrupted: false, wrote: "分 4 段写完，约 2,300 字。", found: ["和第 14 章对不上：湖水那时已经净化干净，这里又写成浑的。"], changed: [] } };
  if (kind === "none") return { ...base, text: "", interrupted: false, process: null, techniques: [] };
  return base;
}

// 很多：12 张阶段卡、100 步、40 章、待处理 30 条、卡名 40 字、每样字都很长
export function manyCard() {
  const names = ["初到异世界", "组队", "想躺平", "魔王军干部", "还债", "王都之行", "温泉乡", "祭典", "雪山", "归途", "新的委托", "一张名字特别特别特别特别特别特别特别特别特别特别长的阶段卡"];
  const stages = names.map((name, i) => ({ id: "m" + i, name, intro: "这一段的介绍写得很长很长，用来看省略号。".repeat(i % 3 + 1), leadIn: i % 2 ? "一件写得特别特别特别特别长的中间发生的事" : "", by: "ai" }));
  const steps = Array.from({ length: 100 }, (_, i) => step("q" + i, "m" + Math.min(11, Math.floor(i / 9)), i % 7 === 3 ? "" : "第 " + (i + 1) + " 步的变故，写得比较长，用来看一格里放不下时怎么换行、会不会出框",
    "一个写得很长很长很长的选择，主角犹豫了半天才定下来", i % 3 !== 0, "结果也写得很长，一句话说不完还要接着往下说",
    { lineId: i % 4 === 0 ? "" : LINES[i % 5].id, written: i < 40, options: i % 5 === 0 ? ["另一条路"] : [], result: { ok: i % 3 !== 0, text: "结果也写得很长，一句话说不完还要接着往下说", tone: i % 6 === 0 ? "bad" : null, extra: i % 6 === 0 ? "另外带来一件很长很长的新情况" : "" } }));
  const chapters = Array.from({ length: 40 }, (_, i) => ({ id: "h" + i, no: i + 1, title: i % 9 === 0 ? "一个特别特别特别特别特别特别特别特别特别特别特别特别长的章名" : "第 " + (i + 1) + " 章的名字", status: i < 25 ? "done" : i === 25 ? "half" : "none", words: 2300,
    stepIds: ["q" + i * 2, "q" + (i * 2 + 1)], story: "这一章的介绍。".repeat(8), outOfDate: i === 30 }));
  const inbox = Array.from({ length: 30 }, (_, i) => ({ id: "t" + i, kind: ["decision", "issue", "new", "error"][i % 4], title: "第 " + (i + 1) + " 件待处理的事，标题写得特别特别特别特别特别特别特别特别特别特别特别特别特别长，要能换行", type: "proposal", body: "第 " + (i + 1) + " 步 · 点击定位", link: "step:q" + i }));
  const m = mainCard();
  return { ...m, card: { ...m.card, id: "km", name: "一张名字特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别长的故事卡名", bookName: "一本书名特别特别特别特别特别特别特别特别特别特别长的小说", premise: "卡纲写得很长。".repeat(60),
    settings: Array.from({ length: 24 }, (_, i) => ({ ref: "entry:st" + i, head: "设定", name: "第 " + (i + 1) + " 条相关设定" })) }, stages, steps, chapters, inbox };
}
