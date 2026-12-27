import { COMMON, jobText } from "../labels/base.js";
import { stepNumber } from "../route/layout.js";
import { NEXT } from "./labels.js";
import { nextChapter, span } from "./model.js";

// 底条「下一步」写哪句话、给哪几个按钮。纯函数；写章的入口只有这一条。
// 输入：next（后端说的下一步 { kind, label, text }，还没读出来是 null）、steps、chapters、run（AI 正在干的活，没有就是 null）、viewing（正在看的那一章，没在看就是 null）。
// 输出：{ busy（前面画金点）, text, hint, actions: [{ key, label, primary, chapterId? }] }
// key：next 照后端说的做｜stop 停下正在干的活｜open-prev 看上一章｜write 写下一章、写这一章｜resume 继续生成｜rewrite 重写这一章
export function nextStep({ next, steps, chapters, run, viewing }) {
  const say = (text, hint = "", actions = [], busy = false) => ({ busy, text, hint, actions });
  const stop = { key: "stop", label: COMMON.stop };

  if (run?.state === "running") return say(jobText(run), "", [stop], true);
  if (run?.state === "waiting") return say(NEXT.waiting, NEXT.waitingHint, [stop]);

  if (viewing?.status === "none") return say(NEXT.chapterNone(viewing.no), "", [{ key: "write", label: NEXT.writeThis, primary: true, chapterId: viewing.id }]);
  if (viewing?.status === "half") {
    return say(NEXT.chapterHalf(viewing.no), "", [
      { key: "rewrite", label: NEXT.rewrite, chapterId: viewing.id },
      { key: "resume", label: NEXT.resume, primary: true, chapterId: viewing.id },
    ]);
  }
  if (!next) return say(COMMON.loading);

  const chapter = next.kind === "write" ? nextChapter(chapters) : null;
  if (!chapter) return say(next.text, "", next.label ? [{ key: "next", label: next.label, primary: true }] : []);

  // 有一章定好了还没写：写它，或者从断的地方接着
  const from = span(steps.flatMap((s, i) => ((chapter.stepIds || []).includes(s.id) ? [stepNumber(steps, i)] : [])));
  const byNo = [...chapters].sort((a, b) => a.no - b.no);
  const prev = byNo[byNo.indexOf(chapter) - 1];
  const half = chapter.status === "half";
  const actions = [{ key: half ? "resume" : "write", label: half ? NEXT.resume : NEXT.write(chapter.no), primary: true, chapterId: chapter.id }];
  if (prev && viewing?.id !== prev.id) actions.unshift({ key: "open-prev", label: NEXT.viewPrev, chapterId: prev.id });
  return say(half ? NEXT.chapterHalf(chapter.no) : NEXT.nextChapter(chapter.no, chapter.title), from ? NEXT.source(from) : "", actions);
}
