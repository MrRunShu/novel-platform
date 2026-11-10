// 问题卡：一次一题；答案存在这个闭包里，上一题/下一题不丢。
import { el, fill, textarea } from "../dom.js";
import { btn, panel, note } from "../ui.js";
import { worldSpec, backPanel, abandonPanel } from "./world_parts.js";

const summarize = (a) => [a.choices.join("、"), a.text.trim()].filter(Boolean).join("；");

// 世界观补完和章节规划用同一张问题卡；世界观专用的侧栏（回头改、剩下的你定）不能带进规划，所以卡本身抽出来共用。
export function questionBody(p, send) {
  const qs = p.card.questions;
  const ans = Object.fromEntries(
    qs.map((q) => {
      const a = p.answers?.[q.id] ?? {};
      return [q.id, { choices: [...(a.choices ?? [])], text: a.text ?? "" }];
    })
  );
  let idx = 0;
  const card = el("div", { class: "panel qcard" });
  const summary = panel({ title: "本站已答" });

  function drawSummary() {
    fill(summary, [
      el("h2", { class: "panel-title" }, "本站已答"),
      qs.map((q, i) => {
        const s = summarize(ans[q.id]);
        return el("div", { class: "answered" }, note(`问题 ${i + 1} · ${q.header}`), el("span", { class: s ? "" : "muted" }, s || "还没答"));
      }),
    ]);
  }

  const submit = () =>
    send({ action: "answer", answers: Object.fromEntries(qs.map((q) => [q.id, { choices: ans[q.id].choices, text: ans[q.id].text }])) });

  function drawCard() {
    const q = qs[idx];
    const a = ans[q.id];
    const marks = [];
    const paint = () =>
      marks.forEach(({ b, o, mark }) => {
        const on = a.choices.includes(o.label);
        b.classList.toggle("on", on);
        b.setAttribute("aria-pressed", String(on));
        mark.textContent = on ? "已选 ✓" : "";
      });
    const pick = (label) => {
      if (q.multi) a.choices = a.choices.includes(label) ? a.choices.filter((c) => c !== label) : [...a.choices, label];
      else a.choices = a.choices.includes(label) ? [] : [label];
      paint();
      drawSummary();
    };
    const options = q.options.map((o, i) => {
      const mark = el("span", { class: "opt-mark" });
      const b = el(
        "button",
        { type: "button", class: "opt", "aria-pressed": "false", onclick: () => pick(o.label) },
        el("span", { class: "num", "aria-hidden": "true" }, i + 1),
        el("span", { class: "opt-body" }, el("strong", {}, o.label), o.description && el("span", { class: "muted" }, o.description)),
        mark
      );
      marks.push({ b, o, mark });
      return b;
    });
    const other = textarea({
      rows: 3,
      value: a.text,
      placeholder: "写下你自己的想法",
      oninput: (ev) => {
        a.text = ev.target.value;
        drawSummary();
      },
    });

    card.replaceChildren(
      el(
        "div",
        { class: "qhead" },
        el("strong", { class: "accent" }, `问题 ${idx + 1} / ${qs.length}`),
        el("span", { class: "dots", "aria-hidden": "true" }, qs.map((_, i) => el("span", { class: i <= idx ? "on" : "" }))),
        el("span", { class: "tag" }, q.header)
      ),
      el("div", { class: "stack-sm" }, el("h1", {}, q.question), el("p", { class: "muted" }, q.multi ? "多选：可以选几项，也可以在最下面自己写。" : "单选：选一项，或在最下面自己写。")),
      el("div", { class: "stack" }, options, el("label", { class: "stack-sm" }, el("span", { class: "label" }, "其他（自己写，可以不填）"), other)),
      el(
        "div",
        { class: "actions top-line" },
        btn("← 上一题", { disabled: idx === 0, onclick: () => ((idx -= 1), drawCard()) }),
        btn("下一题 →", { disabled: idx === qs.length - 1, onclick: () => ((idx += 1), drawCard()) }),
        btn("跳过本卡", { kind: "ghost", onclick: () => send({ action: "skip" }) }),
        btn("提交本卡", { kind: "primary", cls: "push", onclick: submit })
      )
    );
    paint();
  }
  drawSummary();
  drawCard();
  return { card, summary };
}

export function questionSpec(p, send) {
  const { card, summary } = questionBody(p, send);
  return worldSpec(p, "问题卡", `回答「${p.title}」这一站的问题`, {
    metaExtra: p.opinion ? " · 针对你的修改意见" : ` · 本站第 ${p.round + 1} 轮（最多追问 2 轮）`,
    main: [card],
    side: [
      summary,
      // 跳回改某一站期间只回答这张意见卡；回头、剩下的你定都会打乱跳走前那一站的停放状态
      !p.away && backPanel(p, send, p.round > 0, p.index > 0),
      !p.away &&
        !p.opinion &&
        panel(
          { title: "不想一题题答？", cls: "warn" },
          note("点下面，AI 替你补完剩下的所有站，最后给你通读一遍。"),
          btn("剩下的你定", { kind: "warn", onclick: () => send({ action: "rest_auto" }) })
        ),
      p.away && abandonPanel(send),
    ],
  });
}
