import { computed, reactive } from "vue";
import { CHAPTER_STATUS, nextToWrite, verdictOf } from "./chapterInfo.js";
import { formatNumber, wordCount } from "./format.js";
import { LABELS } from "./labels.js";

const L = LABELS.run;
const FALLBACK_TARGET = 2500; // 后端没给目标字数时，进度条按这个估

// 连续写章：卡页上"交给 AI"发现还有没写完的章时，由前端一章一章循环——对"下一个要写的章"发起现有的单章写章，
// 写完再发下一章。没有后台队列、没有新接口：离开页面就停（见 Card.js 的离开确认），已写好的章留着。
// 页面传入：chapters() 当前这张卡的章列表（每章写完页面会重新取，循环靠它找下一章）；
// write 是 useWriteSession 的返回；begin(request) 发起一章写章（请求带 follow:false，页面不跟着换地址），返回 write.start 的结果。
// 对外：on（循环进行中）、start / stop、halt（离开页面前先别开下一章）、cancel（丢掉循环状态）、
// status（聊天里那张状态卡 / 单章那一行要画的东西，没有写章时是 null）。
export function useContinuousWrite({ chapters, write, begin }) {
  const run = reactive({ phase: "idle", wrote: 0, total: 0, stopping: false, message: "" }); // phase: idle | running | done | stopped | error
  let token = 0; // 换卡、离开后，旧循环不能再往下走
  let halted = false;

  const on = computed(() => run.phase === "running");
  const list = () => chapters() ?? [];
  const unwritten = () => list().filter((c) => c.status !== CHAPTER_STATUS.DONE);

  function finish(mine, phase, message = "") {
    if (mine !== token) return;
    Object.assign(run, { phase, message, stopping: false });
  }

  async function start() {
    if (on.value || write.active.value) return;
    const mine = ++token;
    halted = false;
    Object.assign(run, { phase: "running", wrote: 0, total: unwritten().length, stopping: false, message: "" });
    write.clearError();
    let last = null; // 上一次写的章：写完后章表里它还是没写完，说明没取到新数据，再写只会重复
    while (true) {
      if (halted) return finish(mine, "stopped");
      const next = nextToWrite(list());
      if (!next) return finish(mine, "done");
      if (next.id === last) return finish(mine, "error", "没能刷新章表，先停在这里");
      last = next.id;
      const result = await begin({ mode: next.status === CHAPTER_STATUS.PARTIAL ? "continue" : "new", chapterId: next.id, follow: false });
      if (mine !== token) return; // 离开了页面或换了卡
      if (!result) return finish(mine, "stopped");
      if (result.kind !== "done") {
        write.clearError(); // 原因由状态卡说，页面上不再放一条同样的错误
        return finish(mine, result.kind === "stopped" ? "stopped" : "error", result.kind === "error" ? result.message : "");
      }
      run.wrote++;
    }
  }

  // 点"停止"：停掉当前这一章（存成写到一半），循环到此为止
  function stop() {
    if (!on.value || run.stopping) return;
    halted = true;
    run.stopping = true;
    write.stop();
  }
  // 离开页面前先说一声：当前这一章怎么收尾由调用方定，但不要再开下一章
  const halt = () => (halted = true);
  const cancel = () => {
    token++;
    halted = true;
    Object.assign(run, { phase: "idle", stopping: false, message: "" });
  };

  // ---- 聊天里画的东西 ----
  const nameOf = (c, position, title) => L.chapter(position ?? c?.position ?? "", title || c?.title || "");
  const writingChapter = () => list().find((c) => c.id === write.state.chapterId) ?? nextToWrite(list());

  const dots = () =>
    list().map((c) => {
      const cur = write.active.value && write.state.chapterId === c.id;
      const done = c.status === CHAPTER_STATUS.DONE && !cur;
      return { key: c.id, state: cur ? "cur" : done ? "done" : "todo", mark: done ? "✓" : String(c.position) };
    });
  const progress = () => {
    if (write.state.phase !== "writing") return 0;
    return Math.min(99, Math.round((wordCount(write.state.text) / (write.state.target || FALLBACK_TARGET)) * 100));
  };

  // kind 'run'：一排圆点、进度条、停止；kind 'single'：单章写章的一行
  const status = computed(() => {
    if (run.phase !== "idle") {
      const base = { kind: "run", phase: run.phase, dots: dots(), message: run.message };
      if (run.phase === "running") {
        const c = writingChapter();
        return { ...base, title: L.writing(nameOf(c, write.state.position, write.state.title)), sub: L.progress(run.wrote + 1, run.total, run.wrote), pct: progress(), stopping: run.stopping };
      }
      if (run.phase === "done") {
        const words = list().reduce((n, c) => n + wordCount(c.body ?? ""), 0);
        const reached = verdictOf(list().at(-1)?.check)?.kind === "ok";
        return { ...base, title: L.done(list().length), sub: L.doneSub(formatNumber(words), reached) };
      }
      return { ...base, title: L.stopped, sub: L.stoppedSub(run.wrote) };
    }
    if (write.active.value) return { kind: "single", title: L.writing(nameOf(writingChapter(), write.state.position, write.state.title)) };
    return null;
  });

  return { on, start, stop, halt, cancel, status };
}
