// 章节：阅读页（读已存的章 + 写下一章）和章节审阅页（待审阅的草稿）。进入时先问服务器有没有待审阅的草稿。
import { api, novelPath } from "../api.js";
import { el, textarea } from "../dom.js";
import { btn, panel, note, feedbackInput } from "../ui.js";
import { flowBar, okBlock } from "../layout.js";

// 段落分行显示：模型的正文用换行分段
const prose = (body) => el("div", { class: "prose" }, body.split(/\n+/).filter((l) => l.trim()).map((l) => el("p", {}, l.trim())));

export async function chaptersPage({ id, view, novel, param }) {
  const base = novelPath(id);
  let chapters = novel.chapters;
  const nextNo = () => chapters.length + 1;

  // 取要读的那一章；no 为空取最后一章，没有章就是 null。refresh：保存/放弃后重新取章节列表
  async function loadChapter(no, refresh = false) {
    if (refresh) chapters = (await api("GET", base)).chapters;
    const target = no ?? chapters.at(-1)?.no;
    return target == null ? null : api("GET", `${base}/chapters/${target}`);
  }

  // ---- 阅读页 ----
  function drawReader(chapter) {
    const instruction = textarea({ rows: 3, placeholder: "比如：这一章多一点打斗" });
    const generate = () => view.run(() => api("POST", `${base}/chapters/generate`, { instruction: instruction.value }), drawReview, { wait: true });
    const idx = chapter ? chapters.findIndex((c) => c.no === chapter.no) : -1;
    const link = (c, text) => c && el("a", { href: `#/n/${id}/chapters/${c.no}` }, text);

    view.set({
      phase: "章节阅读页",
      doing: "读已经保存的章节，或让模型写下一章",
      sideLeft: true,
      side: [
        panel(
          { title: "写下一章" },
          el("label", { class: "stack-sm" }, note("本章额外要求（可以不填）"), instruction),
          btn(`生成第 ${nextNo()} 章`, { kind: "primary", onclick: generate }),
          note("要等一两分钟。有一章在等你审阅时，进入本页会直接带你去审阅。")
        ),
        el(
          "nav",
          { class: "panel doclist", "aria-label": "已保存的章节" },
          el("h2", { class: "panel-title" }, `已保存的章节（${chapters.length}）`),
          chapters.length === 0 && note("还没有保存的章节。"),
          chapters.map((c) => el("a", { class: "doc-item", href: `#/n/${id}/chapters/${c.no}`, "aria-current": chapter?.no === c.no ? "page" : null }, `第 ${c.no} 章　${c.title}`))
        ),
      ],
      main: [
        chapter
          ? el(
              "article",
              { class: "panel reading" },
              note(`第 ${chapter.no} 章`),
              el("h1", {}, chapter.title),
              prose(chapter.body),
              el("div", { class: "pager top-line" }, link(chapters[idx - 1], "← 上一章") ?? el("span"), link(chapters[idx + 1], "下一章 →") ?? note("没有下一章"))
            )
          : panel({}, note(chapters.length ? "从左边选一章来读。" : "还没有章节。在左边写下第一章的要求，让模型开始写。")),
      ],
    });
  }

  // ---- 审阅页 ----
  function drawReview(p) {
    const feedback = feedbackInput("例如：开头太拖，对话再多一点；不要让女神这么早出场");

    // 三个决定共用。失败时修改意见不动；失败后再问一次服务器：待审阅的章已经不在了
    // （例如重写时模型报错，草稿会丢）就收起审阅区，修改意见留给用户。
    function decide(decision) {
      const fetcher = async () => {
        let r;
        try {
          r = await api("POST", `${base}/chapters/review`, decision);
        } catch (e) {
          const now = await api("GET", `${base}/chapters/pending`).catch(() => null);
          e.draftLost = now !== null && !now.pending;
          throw e;
        }
        if (r.pending) return { review: r };
        // 保存/放弃已经成功，后面取章节失败不能当成决定失败（重试会再发一次决定）
        const chapter = await loadChapter(r.saved ? r.chapter.no : undefined, true).catch(() => undefined);
        return { chapter, saved: r.saved ? r.chapter : null };
      };
      const apply = (x) => {
        if (x.review) return drawReview(x.review);
        drawReader(x.chapter ?? null);
        if (x.saved && x.chapter) history.replaceState(null, "", `#/n/${id}/chapters/${x.saved.no}`);
        const done = x.saved ? `第 ${x.saved.no} 章已保存。` : "已放弃这一章，没有保存。";
        view.notify(okBlock(x.chapter === undefined ? `${done}但刷新章节失败，请刷新页面。` : done));
      };
      const onError = (e) => {
        if (!e.draftLost) return false;
        drawReader(null);
        const kept = decision.feedback && el("label", { class: "stack-sm" }, note("你写的修改意见（已保留，可复制）"), textarea({ value: decision.feedback }));
        view.fail(Object.assign(e, { message: `${e.message}（待审阅的草稿已不在，请重新生成）` }), { extra: kept });
        return true;
      };
      return view.run(fetcher, apply, { wait: decision.action === "revise", onError });
    }

    const revise = () => {
      const text = feedback.take();
      if (text) decide({ action: "revise", feedback: text });
    };

    view.set({
      phase: "章节审阅页",
      doing: `看模型写的第 ${nextNo()} 章草稿，决定同意保存、写意见重写，还是放弃`,
      meta: `已重写 ${p.revision ?? 0} 次`,
      progress: flowBar(["生成", "审阅", "保存"], 1),
      main: [
        el("article", { class: "panel reading" }, note(`草稿 · 第 ${nextNo()} 章`), el("h1", {}, p.draft.title), prose(p.draft.body)),
      ],
      side: [
        panel({ title: "这一章可以吗？" }, btn("同意并保存", { kind: "primary", onclick: () => decide({ action: "approve" }) }), note(`保存后成为第 ${nextNo()} 章，不能再改回草稿。`)),
        panel({ title: "不满意？写下修改意见" }, ...feedback.nodes, btn("按意见重新写", { kind: "outline", onclick: revise }), note("必须写了意见才能重写，可以反复重写。")),
        panel({ title: "注意", cls: "warn" }, note("重写时如果模型出错，这份草稿会丢，需要重新生成。")),
        btn("放弃这一章", { kind: "danger", onclick: () => decide({ action: "discard" }) }),
      ],
    });
  }

  const enter = async () => {
    const p = await api("GET", `${base}/chapters/pending`);
    return p.pending ? { p } : { chapter: await loadChapter(param ? Number(param) : undefined) };
  };
  await view.run(enter, ({ p, chapter }) => (p ? drawReview(p) : drawReader(chapter)));
}
