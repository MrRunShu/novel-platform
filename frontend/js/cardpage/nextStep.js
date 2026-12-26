import { COMMON, jobText } from "../labels/base.js";
import { stepNumber } from "../route/layout.js";
import { NEXT } from "./labels.js";
import { nextChapter, span } from "./model.js";

// 底条「下一步」写哪句话、给哪几个按钮。纯函数；写章的入口只有这一条。
// 输入：card.phase（后端算的阶段）、card.halfway（推演推到一半停了）、stages、steps、chapters、run（AI 正在干的活，没有就是 null；asks 是推演中途会停下来问他）、
//      todoCount（待处理件数，不算优化建议）、viewing（正在看的那一章，没在看就是 null）。
// 输出：{ busy（前面画金点）, text, hint, actions: [{ key, label, primary, chapterId? }] }
// key：push 开始推演｜add-step 自己写第一步｜stop 停下正在干的活｜plan 规划章节｜open-prev 看上一章｜write 写下一章、写这一章｜resume 继续生成｜rewrite 重写这一章
export function nextStep({ card, stages, steps, chapters, run, todoCount, viewing }) {
  const say = (text, hint = "", actions = [], busy = false) => ({ busy, text, hint, actions });
  const stop = { key: "stop", label: COMMON.stop };
  const byNo = [...chapters].sort((a, b) => a.no - b.no);

  if (run && run.state === "running") {
    if (run.kind === "push" || run.kind === "repush") return say(NEXT.pushing, run.asks ? NEXT.pushingHint : "", [stop], true);
    return say(jobText(run), "", [stop], true);
  }
  if (run && run.state === "waiting") return say(NEXT.waiting, NEXT.waitingHint, [stop]);

  if (viewing) {
    if (viewing.status === "none") return say(NEXT.chapterNone(viewing.no), "", [{ key: "write", label: NEXT.writeThis, primary: true, chapterId: viewing.id }]);
    if (viewing.status === "half") {
      return say(NEXT.chapterHalf(viewing.no), "", [
        { key: "rewrite", label: NEXT.rewrite, chapterId: viewing.id },
        { key: "resume", label: NEXT.resume, primary: true, chapterId: viewing.id },
      ]);
    }
  }

  if (card.halfway) {
    const next = nextChapter(chapters);
    const other = next ? { key: next.status === "half" ? "resume" : "write", label: next.status === "half" ? NEXT.resume : NEXT.write(next.no), chapterId: next.id } : { key: "plan", label: NEXT.plan };
    const done = steps.filter((s) => s.result).length;
    return say(NEXT.halfway, NEXT.halfwayHint(done), [...(done ? [other] : []), { key: "push", label: NEXT.pushOn, primary: true }]);
  }
  if (!steps.length && !chapters.length) {
    const saved = stages.findIndex((s) => (s.premise || "").trim());
    if (saved >= 0) return say(NEXT.hasPremise(saved + 1), NEXT.hasPremiseHint, [{ key: "push", label: NEXT.push, primary: true }]);
    return say(NEXT.empty, NEXT.emptyHint, [{ key: "add-step", label: NEXT.addStep }, { key: "push", label: NEXT.push, primary: true }]);
  }
  if (!chapters.length) {
    const actions = [{ key: "push", label: NEXT.pushOn }, { key: "plan", label: NEXT.plan, primary: true }];
    const waiting = card.phase === "review" && todoCount > 0;
    return waiting ? say(NEXT.todo(todoCount), NEXT.todoHint, actions) : say(NEXT.needPlan(steps.length), NEXT.needPlanHint, actions);
  }

  const next = nextChapter(chapters);
  if (!next) return say(viewing ? NEXT.chapterDone(viewing.no) : NEXT.allDone, viewing ? "" : NEXT.allDoneHint);
  const from = span(steps.flatMap((s, i) => ((next.stepIds || []).includes(s.id) ? [stepNumber(steps, i)] : [])));
  const source = from ? NEXT.source(from) : "";
  const prev = byNo[byNo.indexOf(next) - 1];
  const half = next.status === "half";
  const actions = [{ key: half ? "resume" : "write", label: half ? NEXT.resume : NEXT.write(next.no), primary: true, chapterId: next.id }];
  if (prev && (!viewing || viewing.id !== prev.id)) actions.unshift({ key: "open-prev", label: NEXT.viewPrev, chapterId: prev.id });
  return say(half ? NEXT.chapterHalf(next.no) : NEXT.nextChapter(next.no, next.title), source, actions);
}
