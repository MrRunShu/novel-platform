// 整卷一览：卷纲 + 故事卡工作台。数据以服务器为准，每次改动后重新取一遍。
import { api, novelPath } from "../api.js";
import { el, fill, mdBox, textarea } from "../dom.js";
import { btn, panel, note, inlineError, showInline, confirmDialog } from "../ui.js";
import { POSITIONS, cardTitle, cardPos, bodyWithoutTitle } from "./plan_parts.js";

// 概念图 17 左侧的「正文」章节链。拖拽成章、审阅都还没做，所以这里只是静态示意，
// 不读任何数据、不可点击，免得让人以为已经能用。SVG 是下面的静态常量，可以用 innerHTML。
const MOCK_SVG = `<svg viewBox="0 0 360 560" width="100%" role="img" aria-label="正文章节链示意：第 1 到第 3 章三个实心圆用线连接，下面是虚线圆，表示把故事卡拖到这里" style="display:block">
<line x1="60" y1="60" x2="60" y2="420" stroke="#3F7455" stroke-width="3"/>
<circle cx="60" cy="60" r="32" fill="#3F7455"/><text x="60" y="66" font-size="16" font-weight="700" fill="#FFFFFF" text-anchor="middle">第1章</text>
<text x="112" y="58" font-size="15" fill="#24312A">7k2</text><text x="112" y="80" font-size="13" fill="#5B6B60">初到小镇</text>
<circle cx="60" cy="190" r="32" fill="#3F7455"/><text x="60" y="196" font-size="16" font-weight="700" fill="#FFFFFF" text-anchor="middle">第2章</text>
<text x="112" y="188" font-size="15" fill="#24312A">m9x</text><text x="112" y="210" font-size="13" fill="#5B6B60">救下女神</text>
<circle cx="60" cy="320" r="32" fill="#3F7455"/><text x="60" y="326" font-size="16" font-weight="700" fill="#FFFFFF" text-anchor="middle">第3章</text>
<text x="112" y="318" font-size="15" fill="#24312A">q4d</text><text x="112" y="340" font-size="13" fill="#5B6B60">组队去地下城</text>
<circle cx="60" cy="385" r="6" fill="#B9822F"/><line x1="66" y1="385" x2="114" y2="385" stroke="#B9822F" stroke-width="3"/>
<circle cx="150" cy="385" r="36" fill="#FBF3E2" stroke="#B9822F" stroke-width="3" stroke-dasharray="7 6"/>
<text x="150" y="391" font-size="16" font-weight="700" fill="#7A4E12" text-anchor="middle">旁线</text>
<text x="198" y="376" font-size="14" font-weight="700" fill="#7A4E12">把故事卡拖到这里</text>
<text x="198" y="396" font-size="13" fill="#7A4E12">伏笔 / 反派线 / 支线…</text>
<text x="198" y="414" font-size="13" fill="#7A4E12">挂在第 3 章后面</text>
<circle cx="60" cy="450" r="44" fill="#F2C14E" opacity="0.4"/><circle cx="60" cy="450" r="32" fill="#FFF6CF" stroke="#D9A21B" stroke-width="3" stroke-dasharray="7 6"/><text x="60" y="458" font-size="26" fill="#3F7455" text-anchor="middle">＋</text>
<text x="112" y="448" font-size="14" fill="#2F5D43">把故事卡拖到</text><text x="112" y="468" font-size="14" fill="#2F5D43">这里，成为第4章</text>
</svg>`;

function mockChain() {
  const art = el("div", { class: "plan-mock" });
  art.innerHTML = MOCK_SVG;
  return panel(
    { cls: "plan-mock-panel" },
    el("div", { class: "actions" }, el("strong", {}, "正文"), note("示意，本轮不可用")),
    art,
    btn("确定这几章，开始审阅", { kind: "primary", disabled: true }),
    note("确定之后进入审阅：核对设定有没有冲突、故事卡之间推进是不是太快。")
  );
}

// 卷纲摘要：跳过标题行取前几句正文；全是标题就用标题
function outlineBrief(text) {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
  const body = lines.filter((l) => !l.startsWith("#"));
  const pick = (body.length ? body : lines.map((l) => l.replace(/^#+\s*/, ""))).slice(0, 3).join("\n");
  return pick.length > 140 ? `${pick.slice(0, 140)}…` : pick;
}

export async function planBoardPage({ id, view, go }) {
  const base = novelPath(id, "/plan");
  const planHash = `#/n/${id}/plan`;
  let data = { outline: "", cards: [] };
  let pending = false;
  let busyCard = null; // 被规划占着的卡 {id, target}：写章或改卡，删它会放弃这次流程，确认框要说清
  let outlineMode = "closed"; // closed / view / edit
  let selected = null; // 选中的卡 id
  let editing = false;
  let dialog = null; // 打开着的删除确认框
  // 「让 AI 改」的意见框：状态放在闭包里，draw() 重绘不会清掉已经写的字
  let aiOpen = false;
  let aiIdea = "";
  let aiHint = null;

  const noRetry4xx = (e) => !(e.status >= 400 && e.status < 500);
  const fetchAll = async () => {
    const [plan, p] = await Promise.all([api("GET", base), api("GET", base + "/pending")]);
    return { plan, pending: !!p.pending, busyCard: p.pending && (p.target === "chapter" || p.target === "card_edit") ? { id: p.card_id, target: p.target } : null };
  };
  const apply = (r) => {
    data = r.plan;
    pending = r.pending;
    busyCard = r.busyCard;
    if (!data.cards.some((c) => c.id === selected)) {
      selected = null;
      editing = false;
      aiOpen = false;
      aiIdea = "";
    }
    draw();
  };
  // 改动成功后紧接着重新取，任何一步失败都走统一的错误显示。
  // 重试只重新取当前状态：重放 DELETE 会得 404，重放 POST 会重复建卡。
  const mutate = (fn) => view.run(async () => (await fn(), fetchAll()), apply, { canRetry: noRetry4xx, onRetry: () => view.run(fetchAll, apply, { canRetry: noRetry4xx }) });
  // 只有后端同一时间允许一次规划，开始成功就去规划页接着走
  const start = (target) => view.run(() => api("POST", base + "/start", { target, idea: "" }), () => go(planHash), { wait: true, canRetry: noRetry4xx });

  // 改卡要发作者的意见，所以不走固定发 idea:"" 的 start；意见为空在本地拦住
  const startEdit = (c) => {
    const idea = aiIdea.trim();
    showInline(aiHint, idea ? "" : "请先写下你想怎么改这张卡。");
    if (!idea) return;
    view.run(() => api("POST", base + "/start", { target: "card_edit", card_id: c.id, idea }), () => go(planHash), { wait: true, canRetry: noRetry4xx });
  };

  const gate = (label, target, kind = "secondary", cls = "") =>
    btn(label, { kind, cls, disabled: pending, title: pending ? "有一次规划正在进行，请先处理" : null, onclick: () => start(target) });

  // ---- 卷纲 ----
  function outlineBlock() {
    const text = data.outline.trim();
    if (!text) {
      return el(
        "div",
        { class: "plan-nobar" },
        el(
          "div",
          { class: "plan-nobar-text" },
          el("strong", {}, "还没有卷纲"),
          el("span", { class: "small" }, "卷纲只给方向，不是死规定，之后随时能改。有了它，故事卡才知道往哪走。")
        ),
        gate("生成卷纲", "outline", "primary")
      );
    }
    const head = el(
      "div",
      { class: "actions" },
      el("strong", { class: "plan-h" }, "第一卷卷纲"),
      el(
        "span",
        { class: "push actions" },
        btn(outlineMode === "closed" ? "查看 / 修改" : "收起", { onclick: () => ((outlineMode = outlineMode === "closed" ? "view" : "closed"), draw()) }),
        gate("重新生成", "outline")
      )
    );
    const hintLine = note("重新生成会重新走一遍卷纲问询；只有你同意新卷纲后，现在这份才会被覆盖。");
    if (outlineMode === "closed") return panel({}, head, el("span", { class: "plan-brief" }, outlineBrief(text)), hintLine);
    if (outlineMode === "view") {
      return panel({}, head, el("div", { class: "docbox" }, el("div", { class: "doc-head" }, btn("修改", { onclick: () => ((outlineMode = "edit"), draw()) })), mdBox(text)), hintLine);
    }
    const area = textarea({ class: "auto editor", value: data.outline, "aria-label": "编辑卷纲" });
    const hint = inlineError();
    const save = () => {
      const body = area.value.trim();
      showInline(hint, body ? "" : "卷纲不能为空。");
      if (!body) return area.focus();
      outlineMode = "view";
      mutate(() => api("PUT", base + "/outline", { body }));
    };
    setTimeout(() => area.focus());
    return panel({}, head, area, hint, el("div", { class: "actions" }, btn("保存", { kind: "primary", onclick: save }), btn("取消", { onclick: () => ((outlineMode = "view"), draw()) })), hintLine);
  }

  // ---- 故事卡 ----
  function gridBlock() {
    if (!data.cards.length) return el("div", { class: "plan-empty" }, "还没有故事卡。点右上角「＋ 新增故事卡」开始。");
    return [
      note("单击选中看内容，双击进入这张卡写章"),
      el(
        "div",
        { class: "plan-grid" },
        data.cards.map((c) =>
          el(
            "button",
            {
              type: "button",
              class: `plan-card ${c.id === selected ? "on" : ""}`,
              "aria-pressed": String(c.id === selected),
              onclick: () => {
                if (c.id === selected) return;
                selected = c.id;
                editing = false;
                aiOpen = false;
                aiIdea = "";
                draw();
              },
              ondblclick: () => go(`${planHash}/card/${encodeURIComponent(c.id)}`),
            },
            el("span", { class: "actions" }, el("span", { class: "tag" }, `#${c.id}`), note(cardPos(c)), c.status === "已完成" && el("span", { class: "tag warn" }, c.status)),
            el("strong", {}, cardTitle(c))
          )
        )
      ),
    ];
  }

  function aiBox(c) {
    const area = textarea({ rows: 3, class: "auto", value: aiIdea, "aria-label": "你想怎么改？", placeholder: "你想怎么改？比如：结局不要这么悲", oninput: () => (aiIdea = area.value) });
    aiHint = inlineError();
    return el(
      "div",
      { class: "stack" },
      area,
      aiHint,
      el(
        "div",
        { class: "actions" },
        btn("让 AI 改", { kind: "outline", disabled: pending, title: pending ? "有一次规划正在进行，请先处理" : null, onclick: () => startEdit(c) }),
        pending && note("有一次规划正在进行，处理完才能让 AI 改。")
      )
    );
  }

  function detailBlock() {
    const c = data.cards.find((x) => x.id === selected);
    if (!c) return null;
    if (!editing) {
      return el(
        "section",
        { class: "plan-detail", "aria-label": `故事卡 ${c.id}` },
        el(
          "div",
          { class: "actions" },
          el("span", { class: "tag" }, `#${c.id}`),
          note(`建议位置：${cardPos(c)}`)
        ),
        el("h2", { class: "plan-title" }, cardTitle(c)),
        mdBox(bodyWithoutTitle(c), "plan-body"),
        el(
          "div",
          { class: "actions" },
          // 进入写章只是跳转，不受进行中的规划影响
          btn("进入这张卡写章", { kind: "primary", onclick: () => go(`${planHash}/card/${encodeURIComponent(c.id)}`) }),
          btn("让 AI 帮我改这张卡", { kind: "outline", "aria-expanded": String(aiOpen), onclick: () => ((aiOpen = !aiOpen), draw()) }),
          btn("修改", { onclick: () => ((editing = true), draw()) }),
          btn("删除", { kind: "danger", onclick: () => askDelete(c) })
        ),
        aiOpen && aiBox(c)
      );
    }
    let pos = c.position;
    const select = el(
      "select",
      { "aria-label": "建议位置", onchange: (ev) => (pos = ev.target.value) },
      POSITIONS.map((o) => el("option", { value: o.value, selected: o.value === c.position }, o.label))
    );
    const area = textarea({ rows: 6, class: "auto", value: c.body, "aria-label": "故事卡正文" });
    const hint = inlineError();
    const save = () => {
      const body = area.value.trim();
      showInline(hint, body ? "" : "正文不能为空。");
      if (!body) return area.focus();
      editing = false;
      mutate(() => api("PUT", `${base}/cards/${encodeURIComponent(c.id)}`, { position: pos, body }));
    };
    setTimeout(() => area.focus());
    return el(
      "section",
      { class: "plan-detail editing", "aria-label": `修改故事卡 ${c.id}` },
      el(
        "div",
        { class: "actions" },
        el("span", { class: "tag" }, `#${c.id}`),
        el("strong", {}, "正在修改这张卡"),
        el("label", { class: "push actions" }, el("span", { class: "small" }, "建议位置（可不填）"), select)
      ),
      area,
      hint,
      el("div", { class: "actions" }, btn("保存", { kind: "primary", onclick: save }), btn("取消", { onclick: () => ((editing = false), draw()) }))
    );
  }

  // ---- 删除确认框 ----
  function deleteWarning(c) {
    if (c.id === busyCard?.id) {
      const what = busyCard.target === "card_edit" ? "这张卡正在被 AI 修改，删除会放弃这次改卡" : "这张卡正在写章，删除会放弃这次写章";
      return `${what}，已写的章也会一起删除。`;
    }
    return "这张卡下已写的章也会一起删除。";
  }

  function askDelete(c) {
    dialog = confirmDialog(view.root, {
      title: `删除故事卡 ${c.id}？`,
      text: `「${cardTitle(c)}」会被永久删除，不能恢复。` + deleteWarning(c),
      onConfirm: () => {
        selected = null;
        editing = false;
        aiOpen = false;
        aiIdea = "";
        mutate(() => api("DELETE", `${base}/cards/${encodeURIComponent(c.id)}`));
      },
    });
  }

  function draw() {
    dialog?.remove();
    dialog = null;
    const n = data.cards.length;
    const hasOutline = !!data.outline.trim();
    view.set({
      phase: "整卷一览",
      doing: hasOutline || n ? "看这一卷所有故事卡和卷纲；点一张卡看内容，可以修改、删除" : "这本书还没有卷纲，先生成卷纲",
      sideLeft: true,
      side: [mockChain()],
      main: [
        pending &&
          el(
            "div",
            { class: "plan-banner", role: "status" },
            el("strong", {}, "有一次规划正在进行"),
            el("span", { class: "small" }, "先处理完它，才能开始新的卷纲或故事卡。"),
            btn("继续", { kind: "primary", onclick: () => go(planHash) })
          ),
        outlineBlock(),
        el("div", { class: "actions plan-cards-head" }, el("strong", { class: "plan-h big" }, "故事卡"), el("span", { class: "muted" }, n ? `共 ${n} 张` : "还没有故事卡"), el("span", { class: "push" }, gate("＋ 新增故事卡", "card", "primary"))),
        gridBlock(),
        detailBlock(),
      ],
    });
  }

  await view.run(fetchAll, apply);
}
