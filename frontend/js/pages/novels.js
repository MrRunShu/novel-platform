// 小说列表与新建。
import { api } from "../api.js";
import { el } from "../dom.js";
import { btn, panel, note, inlineError, showInline } from "../ui.js";

const fmtDate = (s) => {
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? String(s ?? "") : d.toLocaleDateString("sv-SE");
};

export async function novelsPage({ view, go }) {
  function draw(list) {
    const title = el("input", { type: "text", name: "title", placeholder: "比如：天意爷逼我当勇者", autocomplete: "off" });
    const hint = inlineError();
    const create = (ev) => {
      ev.preventDefault();
      const t = title.value.trim();
      if (!t) {
        showInline(hint, "请先写下书名。");
        return title.focus();
      }
      // 新建后直接进入这本书的世界观补完
      view.run(() => api("POST", "/novels", { title: t }), ({ novel_id }) => go(`#/n/${novel_id}/world`));
    };

    view.set({
      phase: "我的小说",
      doing: "选一本继续写，或者新建一本",
      main: [
        el("h1", {}, list.length ? "继续写哪一本？" : "还没有小说，先新建一本吧"),
        list.map((n) =>
          el(
            "a",
            { class: "novel-card", href: `#/n/${n.novel_id}/world` },
            el("span", { class: "novel-name" }, el("strong", {}, n.title || "(无标题)"), note(`创建于 ${fmtDate(n.created_at)}`)),
            el("span", { class: "accent" }, "进入 →")
          )
        ),
      ],
      side: [
        el(
          "form",
          { class: "panel", onsubmit: create, novalidate: true },
          el("h2", { class: "panel-title" }, "新建一本"),
          el("label", { class: "stack-sm" }, note("书名（必填）"), title),
          hint,
          btn("新建小说", { kind: "primary", type: "submit" }),
          note("新建后会先带你去「世界观补完」。")
        ),
      ],
    });
  }
  await view.run(() => api("GET", "/novels"), draw);
}
