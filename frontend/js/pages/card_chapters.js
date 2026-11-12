// 故事卡页：左栏是卡，右栏是这张卡下已写的章。施工中可以写下一章、标成已完成；已完成只读通读，可重新打开。
// 数据以服务器为准，每次改动后重新取一遍。
import { api, novelPath } from "../api.js";
import { el, mdBox, prose, textarea } from "../dom.js";
import { btn, panel, note } from "../ui.js";
import { cardTitle, cardPos, bodyWithoutTitle } from "./plan_parts.js";

const PREVIEW_LEN = 40;
const preview = (body) => {
  const flat = body.replace(/\s+/g, " ").trim();
  return flat.length > PREVIEW_LEN ? `${flat.slice(0, PREVIEW_LEN)}…` : flat;
};

export async function cardChaptersPage({ id, param, view, go }) {
  const base = novelPath(id, "/plan");
  const cardPath = `${base}/cards/${encodeURIComponent(param)}`;
  const planHash = `#/n/${id}/plan`;
  let card = null;
  let chapters = [];
  let pending = false;
  let idea = "";
  const open = new Set(); // 展开通读的章号

  const noRetry4xx = (e) => !(e.status >= 400 && e.status < 500);
  const fetchAll = async () => {
    const [c, list, p] = await Promise.all([api("GET", cardPath), api("GET", `${cardPath}/chapters`), api("GET", base + "/pending")]);
    return { card: c, chapters: list, pending: !!p.pending };
  };
  const apply = (r) => {
    ({ card, chapters, pending } = r);
    draw();
  };
  // 重试只重新取当前状态，不重放改动
  const mutate = (fn) => view.run(async () => (await fn(), fetchAll()), apply, { canRetry: noRetry4xx, onRetry: () => view.run(fetchAll, apply, { canRetry: noRetry4xx }) });
  const setStatus = (status) => mutate(() => api("PUT", `${cardPath}/status`, { status }));
  const startChapter = () =>
    view.run(() => api("POST", base + "/start", { target: "chapter", card_id: card.id, idea: idea.trim() }), () => go(planHash), { wait: true, canRetry: noRetry4xx });

  function cardPanel() {
    const done = card.status === "已完成";
    return panel(
      {},
      el("div", { class: "actions" }, el("span", { class: "tag" }, `#${card.id}`), note(`建议位置：${cardPos(card)}`), el("span", { class: `push tag ${done ? "" : "warn"}` }, card.status)),
      el("h2", { class: "plan-title" }, cardTitle(card)),
      mdBox(bodyWithoutTitle(card), "plan-body"),
      note("这张卡是一段完整的故事，要写几章由你按故事需要决定。"),
      el("div", { class: "actions" }, el("a", { class: "btn secondary", href: `${planHash}/board` }, "修改这张卡"), done && btn("重新打开，继续写", { kind: "outline", onclick: () => setStatus("施工中") })),
      done && note("发现还有没讲完的，随时重新打开。")
    );
  }

  function chapterItem(c) {
    const isOpen = open.has(c.no);
    return panel(
      {},
      el(
        "div",
        { class: "actions" },
        el("span", { class: "tag" }, `本卡第 ${c.no} 章`),
        el("strong", {}, c.title),
        btn(isOpen ? "收起" : "阅读", {
          cls: "push",
          "aria-expanded": String(isOpen),
          onclick: () => {
            if (isOpen) open.delete(c.no);
            else open.add(c.no);
            draw();
          },
        })
      ),
      isOpen ? prose(c.body) : el("span", { class: "small muted" }, preview(c.body))
    );
  }

  function writeBlocks() {
    const next = Math.max(0, ...chapters.map((c) => c.no)) + 1;
    const ask = textarea({ rows: 3, value: idea, placeholder: "例如：这一章让两人的关系升温一点，先别让魔王出场", "aria-label": "这一章的要求", oninput: (ev) => (idea = ev.target.value) });
    return [
      pending &&
        el(
          "div",
          { class: "plan-banner", role: "status" },
          el("strong", {}, "有一次规划正在进行"),
          el("span", { class: "small" }, "先处理完它，才能开始写新的一章。"),
          btn("继续", { kind: "primary", onclick: () => go(planHash) })
        ),
      panel(
        { title: `写下一章（本卡第 ${next} 章）` },
        el("label", { class: "stack-sm" }, el("span", { class: "small muted" }, "这一章你想要什么？（可以不填，模型会按这张卡和前面的章接着写）"), ask),
        btn("写下一章", { kind: "primary", disabled: pending, title: pending ? "有一次规划正在进行，请先处理" : null, onclick: startChapter })
      ),
      panel(
        { title: "这段故事讲完了？" },
        note("你觉得这段故事已经讲完，就标成“已完成”，再去写下一张卡。标错了可以重新打开继续写。"),
        btn("标成“已完成”", { kind: "outline", onclick: () => setStatus("已完成") })
      ),
      panel({ title: "说明", cls: "warn" }, note("这里的章只属于这张卡，没有全书章号。把卡拼进主线、编全书章号，是以后“接入正文”那一步（本轮不做）。")),
    ];
  }

  function draw() {
    const done = card.status === "已完成";
    view.set({
      phase: done ? "故事卡·已完成" : "故事卡详情",
      doing: done ? "这段故事已经讲完，可以通读，也可以重新打开继续写" : "对着这张卡一章一章写，直到这段故事讲完",
      sideLeft: true,
      side: [cardPanel()],
      main: [
        el("div", { class: "actions" }, el("strong", { class: "plan-h big" }, done ? "这张卡的全部章" : "这张卡已经写的章"), el("span", { class: "muted" }, chapters.length ? `共 ${chapters.length} 章` : "还没有章")),
        chapters.length === 0 && el("div", { class: "plan-empty" }, done ? "这张卡没有写过章。" : "这张卡还没有章，在下面写第一章。"),
        chapters.map(chapterItem),
        done
          ? panel({ title: "说明", cls: "warn" }, note("已完成的卡，章先放在卡里。以后做“接入正文”时，才会把它拼进主线并编全书章号（本轮不做）。"))
          : writeBlocks(),
      ],
    });
  }

  await view.run(fetchAll, apply);
}
