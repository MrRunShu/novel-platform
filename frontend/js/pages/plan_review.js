// 规划的审阅页：卷纲（概念图 11）、故事卡（概念图 13）、章（概念图 24）和改卡（概念图 26）。草稿同意前不写盘，直接编辑也只是换掉草稿。
import { el, mdBox, prose, textarea } from "../dom.js";
import { btn, panel, note, docTabs, feedbackInput, inlineError, showInline } from "../ui.js";
import { planSpec, POSITIONS, CHAPTER_FLOW, CARD_EDIT_FLOW, cardPos } from "./plan_parts.js";

const discardBtn = (send, label = "放弃本次") => btn(label, { kind: "danger", cls: "block", onclick: () => send({ action: "discard" }) });
const backBtn = (p, send, label) => p.can_back && btn(label, { cls: "block", onclick: () => send({ action: "back_round" }) });
const giveUp = () => note("结束这次流程，已经保存的内容不受影响。");

// 「写意见重写」：意见为空时 take() 已就地提示，不发请求
const objectAction = (feedback, send) => () => {
  const text = feedback.take();
  if (text) send({ action: "object", feedback: text });
};

// 正文区：查看 / 编辑两种状态。保存时空正文在这里拦住，不发请求。
function bodyView(draftBody, { tabs, onSave }) {
  let editing = false;
  const box = el("div", { class: tabs ? "docbox" : "" });
  const area = textarea({ class: "auto editor", value: draftBody, "aria-label": "直接编辑正文" });
  const hint = inlineError();
  const save = () => {
    const body = area.value.trim();
    showInline(hint, body ? "" : "正文不能为空。");
    if (body) onSave(body);
  };
  // 故事卡没有标签切换，靠这个回到查看态并丢掉没保存的改动
  const cancel = () => {
    editing = false;
    area.value = draftBody;
    showInline(hint, "");
    draw();
  };
  const draw = () =>
    box.replaceChildren(
      ...[
        tabs && docTabs(["查看", "直接编辑"], editing ? "直接编辑" : "查看", (n) => ((editing = n === "直接编辑"), draw())),
        editing
          ? el(
              "div",
              { class: "doc-edit stack" },
              area,
              hint,
              el("div", { class: "actions" }, btn("保存修改", { kind: "outline", onclick: save }), !tabs && btn("取消", { onclick: cancel }), note("保存后仍停在这一页，同意了才会存盘。"))
            )
          : mdBox(draftBody),
      ].filter(Boolean)
    );
  draw();
  return {
    box,
    startEdit: () => ((editing = true), draw()),
    // 编辑框里的字和已保存的草稿不同时，直接同意会批准旧草稿，所以同意前要拦住
    guardApprove() {
      if (!editing || area.value.trim() === draftBody.trim()) return false;
      showInline(hint, "你改了文字还没保存，请先点「保存修改」，或取消编辑");
      area.focus();
      return true;
    },
    // 改建议位置时带上正在编辑、还没保存的文字，免得被丢掉
    current: () => (editing && area.value.trim()) || draftBody,
  };
}

function outlineSpec(p, send) {
  const view = bodyView(p.draft.body, { tabs: true, onSave: (body) => send({ action: "edit", body }) });
  const feedback = feedbackInput("比如：第一卷不要出现太强的敌人，卷末的关键战斗放小一点");
  const object = objectAction(feedback, send);
  return planSpec(p, "卷纲审阅", "看第一卷的卷纲草稿，决定同意、直接改，还是写意见重写", {
    now: 0,
    meta: p.revision > 0 ? `已重写 ${p.revision} 次` : undefined,
    main: [view.box],
    side: [
      panel({ title: "满意吗？" }, btn("同意，开始做故事卡", { kind: "primary", onclick: () => view.guardApprove() || send({ action: "approve" }) }), note("卷纲只给方向，不是死规定，之后随时能回来改。")),
      panel({ title: "不满意？写下修改意见" }, ...feedback.nodes, btn("反对并重写", { kind: "outline", onclick: object }), note("必须写了意见才能重写。想直接动手，点「直接编辑」。")),
      panel({ title: "想回头改？" }, backBtn(p, send, "回到上一轮问询（答案会填好）"), discardBtn(send), giveUp()),
    ],
  });
}

function cardSpec(p, send) {
  let pos = p.draft.position || "";
  const view = bodyView(p.draft.body, { tabs: false, onSave: (body) => send({ action: "edit", body, position: pos }) });
  const select = el(
    "select",
    { "aria-label": "建议位置", onchange: (ev) => ((pos = ev.target.value), send({ action: "edit", body: view.current(), position: pos })) },
    POSITIONS.map((o) => el("option", { value: o.value, selected: o.value === pos }, o.label))
  );
  const feedback = feedbackInput("比如：关系升温太快，先只写搭伙冒险，兵器放到下一张卡");
  const object = objectAction(feedback, send);
  const head = el(
    "div",
    { class: "doc-head" },
    el("span", { class: "tag" }, `#${p.draft.id}`),
    note("编号是随机生成的，不代表顺序"),
    el("label", { class: "push actions" }, el("span", { class: "small" }, "建议位置（可不填）"), select)
  );
  return planSpec(p, "故事卡审阅", "看这张故事卡的草稿，决定同意、直接改，还是写意见重写", {
    now: 2,
    meta: p.revision > 0 ? `已重写 ${p.revision} 次` : undefined,
    main: [el("div", { class: "docbox" }, head, view.box)],
    side: [
      panel({ title: "这张卡可以吗？" }, btn("同意并保存", { kind: "primary", onclick: () => view.guardApprove() || send({ action: "approve" }) }), btn("直接修改文字", { onclick: view.startEdit })),
      panel({ title: "不满意？写下修改意见" }, ...feedback.nodes, btn("按意见重新写", { kind: "outline", onclick: object }), note("必须写了意见才能重写。")),
      panel({ title: "想回头改？" }, backBtn(p, send, "回到上一轮讨论（答案会填好）"), discardBtn(send), giveUp()),
      panel({ title: "提醒", cls: "warn" }, note("保存的是这一张。改它不会影响别的故事卡。")),
    ],
  });
}

// 章不能直接编辑：只有同意、写意见重写、放弃
function chapterSpec(p, send) {
  const feedback = feedbackInput("例如：开头太拖；两人对话再多一点");
  const object = objectAction(feedback, send);
  return planSpec(p, "章节审阅", "看模型写的这一章，决定同意、写意见重写，还是放弃", {
    now: 1,
    flow: CHAPTER_FLOW,
    meta: p.revision > 0 ? `已重写 ${p.revision} 次` : undefined,
    main: [
      el(
        "div",
        { class: "panel reading" },
        el("div", { class: "actions" }, el("span", { class: "tag" }, `草稿 · 故事卡 #${p.card_id}`)),
        el("h1", {}, p.draft.title),
        prose(p.draft.body)
      ),
    ],
    side: [
      panel({ title: "这一章可以吗？" }, btn("同意，存进这张卡", { kind: "primary", onclick: () => send({ action: "approve" }) }), note("存成这张卡的下一章，不编全书章号。")),
      panel({ title: "不满意？写下修改意见" }, ...feedback.nodes, btn("按意见重新写", { kind: "outline", onclick: object }), note("必须写了意见才能重写。")),
      panel({ title: "模型这次参考了" }, note("设定 · 前提提要（卷纲、这张卡、本卡已写的章） · 写作技巧 · 你的意见")),
      discardBtn(send, "放弃这一章"),
    ],
  });
}

// 改卡：旧版和新稿左右并排，只能同意覆盖、写意见重改或放弃，不放直接编辑。
// 旧卡和卡下的章由 plan.js 在这一步额外取回（extra）。
function cardEditSpec(p, send, extra) {
  const feedback = feedbackInput("比如：结局不要这么悲，保留两人的误会");
  const version = (label, c) =>
    el(
      "section",
      { class: "docbox", "aria-label": label },
      el("div", { class: "doc-head" }, el("strong", {}, label), note(`建议位置：${cardPos(c)}`)),
      mdBox(c.body)
    );
  const chapters = extra.chapters.length;
  return planSpec(p, "改卡审阅", "对照旧版和 AI 写的新稿，决定同意覆盖、写意见重改，还是放弃", {
    now: 1,
    flow: CARD_EDIT_FLOW,
    meta: p.revision > 0 ? `已重写 ${p.revision} 次` : undefined,
    main: [el("div", { class: "editgrid" }, version("旧版", extra.card), version("新稿", p.draft))],
    side: [
      panel({ title: "这样改可以吗？" }, btn("同意，覆盖这张卡", { kind: "primary", onclick: () => send({ action: "approve" }) }), note("覆盖后编号和状态不变。")),
      panel({ title: "不满意？写下修改意见" }, ...feedback.nodes, btn("再写意见重新改", { kind: "outline", onclick: objectAction(feedback, send) }), note("必须写了意见才能重改。")),
      discardBtn(send, "放弃（保留旧版）"),
      chapters > 0 && panel({ title: "提醒", cls: "warn" }, note(`改卡不会改已写的章。这张卡下的 ${chapters} 章原样保留。`)),
    ],
  });
}

export function planReviewSpec(p, send, extra) {
  return { outline: outlineSpec, card: cardSpec, chapter: chapterSpec, card_edit: cardEditSpec }[p.target](p, send, extra);
}
