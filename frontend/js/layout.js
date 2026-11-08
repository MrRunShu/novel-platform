// 页面外壳：顶栏、阶段条、进度条，以及等待块 / 错误块 / 成功块，和统一的「等模型、出错重试」流程（view.run）。
import { el, fill } from "./dom.js";
import { btn } from "./ui.js";

const NAV = [
  { key: "library", label: "设定库" },
  { key: "world", label: "世界观补完" },
  { key: "plan", label: "章节规划" },
  { key: "chapters", label: "章节" },
];
const navLabel = (key) => NAV.find((n) => n.key === key)?.label;

const ICONS = {
  err: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="7" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
  ok: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="8 12.5 11 15.5 16 9"/></svg>',
};
// SVG 是上面的静态常量，不含用户或模型文本，所以这里可以用 innerHTML
const icon = (name) => {
  const s = el("span", { class: `icon ${name}`, "aria-hidden": "true" });
  s.innerHTML = ICONS[name];
  return s;
};

// ---- 阶段条下面的进度 ----
// current：已定稿的站数（下标 < current 的站打勾）；active：正在处理的站下标。
export function stepsBar(steps, { current, active, err = false }) {
  return el(
    "ol",
    { class: "stations", "aria-label": "五站进度" },
    steps.map((s, i) => {
      const state = i === active ? (err ? "err" : "cur") : i < current ? "done" : "todo";
      const mark = { done: "✓", err: "!", cur: i + 1, todo: i + 1 }[state];
      const label = { done: "已完成", err: "出错", cur: "当前", todo: "未开始" }[state];
      return el(
        "li",
        { class: `st ${state}`, "aria-current": state === "cur" || state === "err" ? "step" : null },
        el("span", { class: "dot", "aria-hidden": "true" }, mark),
        el("span", { class: "st-name" }, s.title),
        el("span", { class: "sr" }, `（${label}）`)
      );
    })
  );
}

// 线性流程：labels 里下标 now 是现在
export function flowBar(labels, now) {
  const circled = "①②③④⑤⑥⑦⑧⑨";
  return el(
    "ol",
    { class: "flow", "aria-label": "流程" },
    labels.map((l, i) =>
      el("li", { class: i === now ? "now" : "", "aria-current": i === now ? "step" : null }, `${circled[i]} ${l}${i < now ? " ✓" : i === now ? "（现在）" : ""}`)
    )
  );
}

// ---- 状态块 ----
const ERR_HINTS = {
  0: "没有连上服务器，请确认后端在运行。",
  400: "这个操作没有被接受，请看下面的具体原因。",
  404: "找不到要操作的内容。",
  502: "模型这次没有按要求回复，所以没能继续。",
};

export function errorCard({ title = "这一步出错了", lead, detail, retry, extra, large = false }) {
  return el(
    "div",
    { class: `err-card ${large ? "large" : ""}`, role: "alert" },
    el("div", { class: "err-head" }, icon("err"), el("h2", {}, title)),
    lead && el("p", {}, lead),
    detail && el("div", { class: "err-detail" }, el("strong", {}, "具体原因"), el("div", {}, detail)),
    extra,
    retry && el("div", { class: "row" }, btn("重试", { kind: "primary", onclick: retry }))
  );
}

function errorBlock(e, { retry, extra } = {}) {
  const detail = e.error ? `${e.error}：${e.detail}` : e.message;
  return errorCard({ lead: ERR_HINTS[e.status] ?? "出了点问题。", detail, retry, extra });
}

export const okBlock = (text) => el("div", { class: "ok-block", role: "status" }, icon("ok"), el("span", {}, text));

// 流式输出以后往 .stream 里写；现在只放等待状态
function waitBlock(stream) {
  return el(
    "div",
    { class: "wait", role: "status" },
    el("div", { class: "wait-head" }, el("span", { class: "spinner", "aria-hidden": "true" }), el("strong", {}, "模型正在写，需要一两分钟，请不要关闭页面。")),
    stream
  );
}

// ---- 视图：一次路由对应一个，路由变了 alive() 就变 false，之后所有异步结果都丢弃 ----
export function createView({ alive, novelId, nav }) {
  const bar = el("header", { class: "topbar" });
  const band = el("div", { class: "band", hidden: true });
  const notice = el("div", { class: "notice" });
  const main = el("div", { class: "col-main" });
  const side = el("div", { class: "col-side" });
  const content = el("div", { class: "content" }, notice, main, side);
  const root = el("div", { class: "app" }, bar, band, content);
  const stream = el("div", { class: "stream", "aria-live": "polite", "data-stream": "" });
  let title = "";

  function drawBar() {
    const crumbs = [el("a", { class: "brand", href: "#/" }, "网文平台")];
    if (novelId) crumbs.push("/", el("span", {}, title), "/", el("span", { class: "muted" }, navLabel(nav) ?? ""));
    fill(bar, [
      el("div", { class: "crumbs" }, crumbs),
      novelId &&
        el(
          "nav",
          { class: "nav", "aria-label": "本书栏目" },
          NAV.map((n) => el("a", { href: `#/n/${novelId}/${n.key}`, "aria-current": n.key === nav ? "page" : null }, n.label))
        ),
    ]);
  }
  drawBar();

  const notify = (node) => fill(notice, node);

  // spec: {phase, doing, meta, tone, progress, main[], side[], sideLeft, cls}
  function set(spec) {
    notify(null);
    band.hidden = false;
    band.className = `band ${spec.tone ?? ""}`;
    fill(band, [
      el("div", { class: "band-row" }, el("span", { class: "pill" }, spec.phase), el("span", { class: "doing" }, `现在在干什么：${spec.doing}`), spec.meta && el("span", { class: "meta" }, spec.meta)),
      spec.progress,
    ]);
    content.className = `content ${spec.cls ?? ""}`;
    fill(main, spec.main);
    fill(side, spec.side);
    side.hidden = !side.childElementCount;
    side.classList.toggle("left", !!spec.sideLeft);
    document.title = `${spec.phase} · 网文平台`;
  }

  // 等模型期间禁用内容区的按钮和下拉框（位置 select 也会发请求）；结束后只恢复自己禁用的那些
  let locked = [];
  function lock(on) {
    if (on) {
      locked = [...content.querySelectorAll("button, select")].filter((b) => !b.disabled && !notice.contains(b));
      locked.forEach((b) => (b.disabled = true));
    } else {
      locked.forEach((b) => (b.disabled = false));
      locked = [];
    }
    content.setAttribute("aria-busy", String(on));
  }

  function fail(e, opts) {
    notify(errorBlock(e, opts));
  }

  // fetcher() 取数据，apply(result) 画界面。出错时显示红色块，「重试」重新执行同一对 fetcher/apply。
  // onError(e) 返回 true 表示调用方已自行处理这次错误。
  // canRetry(e)：这种错误重试有没有意义；onRetry：重试时改做别的（例如重新取当前状态），默认重跑 fetcher。
  // apply 抛错说明取数已成功，重跑 fetcher 可能把已生效的请求重发，所以只有给了 onRetry 才显示重试。
  async function run(fetcher, apply, { wait = false, onError, canRetry = () => true, onRetry } = {}) {
    const retry = onRetry ?? (() => run(fetcher, apply, { wait, onError, canRetry }));
    lock(true);
    notify(wait ? waitBlock(stream) : null);
    stream.replaceChildren();
    try {
      let result;
      try {
        result = await fetcher();
      } catch (e) {
        if (alive() && !onError?.(e)) fail(e, { retry: canRetry(e) ? retry : null });
        return;
      }
      if (!alive()) return;
      notify(null);
      try {
        apply(result);
      } catch (e) {
        fail(e, { retry: onRetry });
      }
    } finally {
      if (alive()) lock(false);
    }
  }

  return {
    root,
    alive,
    set,
    run,
    fail,
    notify,
    stream,
    setNovelTitle(t) {
      title = t;
      drawBar();
    },
  };
}
