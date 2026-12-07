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
// 重写（startRewrite）：聚焦页批注"重写本章"确认后，对指定的几章按次序一章接一章重写，和连续写章共用同一份状态，
// 所以页面按钮锁定、停止、离开页面的确认都不用另做一套。
// 对外：on（循环进行中）、rewriting（进行中的是重写）、start / startRewrite / stop、halt（离开页面前先别开下一章）、cancel（丢掉循环状态）、
// status（聊天里那张状态卡 / 单章那一行要画的东西，没有写章时是 null）。
export function useContinuousWrite({ chapters, write, begin }) {
  const run = reactive({ phase: "idle", wrote: 0, total: 0, stopping: false, message: "", rewrite: false, ids: [] }); // ids：重写时只给这几章画圆点；phase: idle | running | done | stopped | error
  let token = 0; // 换卡、离开后，旧循环不能再往下走
  let halted = false;

  const on = computed(() => run.phase === "running");
  const rewriting = computed(() => on.value && run.rewrite); // 离开页面的确认要说"重写"而不是"写章"
  const list = () => chapters() ?? [];
  const unwritten = () => list().filter((c) => c.status !== CHAPTER_STATUS.DONE);

  function finish(mine, phase, message = "") {
    if (mine !== token) return;
    Object.assign(run, { phase, message, stopping: false, at: Date.now() });
  }

  async function start() {
    if (on.value || write.active.value) return;
    const mine = ++token;
    halted = false;
    Object.assign(run, { phase: "running", wrote: 0, total: unwritten().length, stopping: false, message: "", rewrite: false, ids: [] });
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

  // items：按次序要重写的章 [{chapterId, idea}]；每章写完调 onDone(item)。某一章没写完（停止、出错）就停，后面的不动
  async function startRewrite(items, onDone) {
    if (on.value || write.active.value || !items.length) return;
    const mine = ++token;
    halted = false;
    Object.assign(run, { phase: "running", wrote: 0, total: items.length, stopping: false, message: "", rewrite: true, ids: items.map((i) => i.chapterId) });
    write.clearError();
    for (const item of items) {
      if (halted) return finish(mine, "stopped");
      const result = await begin({ mode: "rewrite", chapterId: item.chapterId, idea: item.idea, follow: false });
      if (mine !== token) return;
      if (!result) return finish(mine, "stopped");
      if (result.kind !== "done") {
        write.clearError();
        return finish(mine, result.kind === "stopped" ? "stopped" : "error", result.kind === "error" ? result.message : "");
      }
      run.wrote++;
      onDone(item);
    }
    finish(mine, "done");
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

  // 每章一个圆点（items），focus 是状态卡画在正中间的那个圆点的下标。
  // 重写只画被重写的那几章：这些章本来都是写完的，"✓"要等它们各自重写完才亮。
  // focus：正在写的章；停止后、两章之间的空隙（下一章请求还没出字）没有正在写的章，就取第一个没写完的；全写完了（写完的状态卡）取倒数第二个，这样两侧加中间刚好是最后三章。
  const dots = () => {
    const chapters = run.rewrite ? run.ids.map((id) => list().find((c) => c.id === id)).filter(Boolean) : list();
    const items = chapters.map((c) => {
      let cur, done;
      if (run.rewrite) {
        const index = run.ids.indexOf(c.id);
        cur = run.phase === "running" && index === run.wrote;
        done = index < run.wrote;
      } else {
        cur = write.active.value && write.state.chapterId === c.id;
        done = c.status === CHAPTER_STATUS.DONE && !cur;
      }
      return { key: c.id, state: cur ? "cur" : done ? "done" : "todo", mark: done ? "✓" : String(c.position) };
    });
    let focus = items.findIndex((d) => d.state === "cur");
    if (focus < 0) focus = items.findIndex((d) => d.state !== "done");
    if (focus < 0) focus = Math.max(0, items.length - 2);
    return { items, focus };
  };
  const progress = () => {
    if (write.state.phase !== "writing") return 0;
    return Math.min(99, Math.round((wordCount(write.state.text) / (write.state.target || FALLBACK_TARGET)) * 100));
  };

  // kind 'run'：一排圆点、进度条、停止；kind 'single'：单章写章的一行
  const status = computed(() => {
    // 停止后不留状态卡（点停止的人已经知道停了，已写的章和写到一半的章在章表里看得到）；出错和写完才留
    if (run.phase !== "idle" && run.phase !== "stopped") {
      const base = { kind: "run", phase: run.phase, at: run.at, dots: dots(), message: run.message };
      if (run.phase === "running") {
        const c = writingChapter();
        return { ...base, title: L.writing(nameOf(c, write.state.position, write.state.title)), sub: L.progress(run.wrote + 1, run.total, run.wrote), pct: progress(), stopping: run.stopping };
      }
      if (run.phase === "done") {
        const words = list().reduce((n, c) => n + wordCount(c.body ?? ""), 0);
        const reached = verdictOf(list().at(-1)?.check)?.kind === "ok";
        if (run.rewrite) return { ...base, title: L.rewriteDone(run.total), sub: L.doneSub(formatNumber(words), false) };
        return { ...base, title: L.done(list().length), sub: L.doneSub(formatNumber(words), reached) };
      }
      return { ...base, title: L.stopped, sub: run.rewrite ? L.rewriteStoppedSub(run.wrote) : L.stoppedSub(run.wrote) }; // 走到这里只剩出错：标题沿用“已停止”，原因由 message 显示
    }
    if (write.active.value) return { kind: "single", title: L.writing(nameOf(writingChapter(), write.state.position, write.state.title)) };
    return null;
  });

  return { on, rewriting, start, startRewrite, stop, halt, cancel, status };
}
