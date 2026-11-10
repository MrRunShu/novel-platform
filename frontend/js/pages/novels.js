// 小说列表与新建。
import { api, novelPath } from "../api.js";
import { el } from "../dom.js";
import { btn, panel, note, inlineError, showInline, confirmDialog } from "../ui.js";

const fmtDate = (s) => {
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? String(s ?? "") : d.toLocaleDateString("sv-SE");
};

export async function novelsPage({ view, go }) {
  // 改名 / 删除后重新取列表重画。4xx（比如已被删）重试没有意义。
  const reload = (fn) => view.run(async () => (await fn(), api("GET", "/novels")), draw, { canRetry: (e) => !(e.status >= 400 && e.status < 500) });

  function card(n) {
    const link = el(
      "a",
      { class: "novel-link", href: `#/n/${n.novel_id}/world` },
      el("span", { class: "novel-name" }, el("strong", {}, n.title || "(无标题)"), note(`创建于 ${fmtDate(n.created_at)}`)),
      el("span", { class: "accent" }, "进入 →")
    );
    const buttons = el(
      "span",
      { class: "actions" },
      btn("改名", { onclick: () => startRename() }),
      btn("删除", {
        kind: "danger",
        onclick: () =>
          confirmDialog(view.root, {
            title: `删除《${n.title || "无标题"}》？`,
            text: "这本书的设定、正文、规划和进行中的流程都会被永久删除，不能恢复。",
            onConfirm: () => reload(() => api("DELETE", novelPath(n.novel_id))),
          }),
      })
    );
    const box = el("div", { class: "novel-card" }, link, buttons);

    function startRename() {
      const input = el("input", { type: "text", name: "title", value: n.title, "aria-label": "新书名", autocomplete: "off" });
      const hint = inlineError();
      const restore = () => {
        form.replaceWith(link);
        buttons.hidden = false;
        buttons.firstChild.focus();
      };
      const save = () => {
        const t = input.value.trim();
        showInline(hint, t ? "" : "书名不能为空。");
        if (!t) return input.focus();
        reload(() => api("PUT", novelPath(n.novel_id), { title: t }));
      };
      const form = el(
        "form",
        { class: "novel-rename", onsubmit: (ev) => (ev.preventDefault(), save()), novalidate: true },
        input,
        hint,
        el("span", { class: "actions" }, btn("保存", { kind: "primary", type: "submit" }), btn("取消", { onclick: restore }))
      );
      form.addEventListener("keydown", (ev) => ev.key === "Escape" && restore());
      link.replaceWith(form);
      buttons.hidden = true;
      input.focus();
      input.select();
    }
    return box;
  }

  // 当前模型面板：info 是 GET/PUT /api/model 的结果；null（后端没启用模型选择）时不显示。
  let modelInfo = null;
  function modelPanel() {
    if (!modelInfo) return null;
    const box = panel({});
    const show = () => {
      const { current, options } = modelInfo;
      const label = options.find((o) => o.id === current.provider)?.label ?? current.provider;
      const change = btn("更换", { onclick: () => edit(change) });
      box.replaceChildren(
        el("div", { class: "actions" }, el("span", {}, `当前模型：${label} / ${current.model || "（未设置）"} `, note(current.source)), change)
      );
    };
    const edit = (opener) => {
      const { current, options } = modelInfo;
      const pick = el(
        "select",
        { name: "provider", "aria-label": "提供方" },
        options.map((o) => el("option", { value: o.id, disabled: !o.has_key, selected: o.id === current.provider }, o.has_key ? o.label : `${o.label}（未配置密钥）`))
      );
      const defaultFor = () => (pick.value === current.provider ? current.model : options.find((o) => o.id === pick.value)?.default_model ?? "");
      const input = el("input", { type: "text", name: "model", value: defaultFor(), "aria-label": "型号", autocomplete: "off" });
      let touched = false;
      input.addEventListener("input", () => (touched = true));
      pick.addEventListener("change", () => touched || (input.value = defaultFor()));
      const hint = inlineError();
      const restore = () => {
        show();
        box.querySelector("button").focus();
      };
      const save = () => {
        const model = input.value.trim();
        showInline(hint, model ? "" : "型号不能为空。");
        if (!model) return input.focus();
        view.run(
          () => api("PUT", "/model", { provider: pick.value, model }),
          (info) => ((modelInfo = info), show(), box.querySelector("button").focus()),
          { canRetry: (e) => !(e.status >= 400 && e.status < 500) }
        );
      };
      const form = el(
        "form",
        { class: "stack-sm", onsubmit: (ev) => (ev.preventDefault(), save()), novalidate: true },
        el("h2", { class: "panel-title" }, "更换模型"),
        el("label", { class: "stack-sm" }, note("提供方"), pick),
        el("label", { class: "stack-sm" }, note("型号"), input),
        note("型号名以服务商官方文档为准，填错了要等第一次生成时才会报错。"),
        options.some((o) => !o.has_key) && note("想用没配置的提供方，请先在 .env 里加密钥并重启后端。"),
        hint,
        el("span", { class: "actions" }, btn("保存", { kind: "primary", type: "submit" }), btn("取消", { onclick: restore }))
      );
      form.addEventListener("keydown", (ev) => ev.key === "Escape" && restore());
      box.replaceChildren(form);
      pick.focus();
    };
    show();
    return box;
  }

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
        modelPanel(),
        el("h1", {}, list.length ? "继续写哪一本？" : "还没有小说，先新建一本吧"),
        list.map(card),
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
  // 模型信息取不到（400：后端没启用模型选择）时只是不显示面板，不影响书架
  const modelOrNull = () => api("GET", "/model").catch((e) => (e.status === 400 ? null : Promise.reject(e)));
  await view.run(
    async () => {
      const [list, info] = await Promise.all([api("GET", "/novels"), modelOrNull()]);
      return { list, info };
    },
    ({ list, info }) => ((modelInfo = info), draw(list))
  );
}
