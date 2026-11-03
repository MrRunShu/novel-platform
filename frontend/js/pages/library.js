// 设定库：文档清单完全来自 GET /docs 的键，数量和名字都不写死。
import { api, novelPath } from "../api.js";
import { el, mdBox, textarea } from "../dom.js";
import { btn, note } from "../ui.js";
import { okBlock } from "../layout.js";

export async function libraryPage({ id, view, param }) {
  const url = (name) => `#/n/${id}/library/${encodeURIComponent(name)}`;

  function show(docs) {
    const names = Object.keys(docs);
    if (!names.length) return view.set({ phase: "设定库", doing: "这本书还没有设定文档", main: [note("没有设定文档。")] });
    const cur = names.includes(param) ? param : names[0];
    const box = el("section", { class: "docbox" });

    const list = el(
      "nav",
      { class: "panel doclist", "aria-label": "设定文档" },
      names.map((n) =>
        el("a", { class: "doc-item", href: url(n), "aria-current": n === cur ? "page" : null }, el("span", {}, n), el("span", { class: "note" }, docs[n].trim() ? "已写" : "还没内容"))
      )
    );

    const head = (...actions) => el("div", { class: "doc-head" }, el("strong", { class: "doc-name" }, cur), el("span", { class: "push actions" }, actions));

    function drawView() {
      const text = docs[cur];
      box.replaceChildren(
        head(btn(text.trim() ? "编辑" : "开始写", { kind: "primary", onclick: drawEdit })),
        text.trim()
          ? mdBox(text)
          : el("div", { class: "empty" }, el("p", {}, "还没有内容"), el("a", { class: "btn outline", href: `#/n/${id}/world` }, "去世界观补完"), note("也可以点「开始写」直接动手写。"))
      );
    }

    function drawEdit() {
      const editor = textarea({ class: "auto editor", value: docs[cur], "aria-label": `编辑「${cur}」` });
      const save = () => {
        const text = editor.value;
        view.run(
          () => api("PUT", `${novelPath(id, "/docs")}/${encodeURIComponent(cur)}`, { body: text }),
          () => {
            docs[cur] = text;
            drawView();
            view.notify(okBlock(`「${cur}」已保存。`));
          }
        );
      };
      box.replaceChildren(head(btn("保存", { kind: "primary", onclick: save }), btn("取消", { onclick: drawView })), el("div", { class: "doc-edit" }, editor));
      editor.focus();
    }

    drawView();
    view.set({ phase: "设定库", doing: "查看和修改这本书的设定文档，随时可以进来，和补完流程无关", sideLeft: true, side: [list], main: [box] });
  }

  await view.run(() => api("GET", novelPath(id, "/docs")), show);
}
