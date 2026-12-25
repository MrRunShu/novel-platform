import { computed, ref, watch } from "vue";
import { CHAPTER_STATUS, nextToWrite, verdictOf } from "./chapterInfo.js";
import { formatNumber, wordCount } from "./format.js";
import { LABELS } from "./labels.js";
import { isRun, onlyUpdateLeft } from "./writeSession.js";

const L = LABELS.run;
const FALLBACK_TARGET = 2500; // 后端没给目标字数时，进度条按这个估

// 连续写章：卡页上"交给 AI"把这张卡没写的章一章接一章写完；聚焦页批注"重写本章"确认后，按次序重写指定的几章。
// 一章接一章是后端那件写章的活在做（见 writeSession.js），这里只是发起它、把它的进度画成状态卡，
// 所以离开页面照样写，回来看得到写到第几章。
// 页面传入：chapters() 当前这张卡的章列表（每章写完页面会重新取）；write 是 useWriteSession 的返回。
// 对外：on（连续写章进行中）、rewriting（进行中的是重写）、start / startRewrite / stop、
// status（聊天里那张状态卡 / 单章那一行要画的东西，没有写章时是 null）。
export function useContinuousWrite({ chapters, write }) {
  const job = computed(() => (isRun(write.job.value) ? write.job.value : null));
  const on = computed(() => job.value?.state === "running");
  const rewriting = computed(() => on.value && job.value.detail.mode === "rewrite");
  const stopping = ref(false);
  const watched = ref(null); // 这个页面看着它跑过的那件活：它写完了才留"写完了"的状态卡，回来时早就写完的不再提
  const endedAt = ref(0);
  const list = () => chapters() ?? [];

  watch(
    job,
    (j) => {
      if (j?.state === "running") {
        watched.value = j.id;
        endedAt.value = 0;
      } else if (j && watched.value === j.id) {
        stopping.value = false;
        endedAt.value ||= Date.now();
      }
    },
    { immediate: true },
  );

  function start() {
    if (on.value || write.active.value) return;
    return write.startItems([], { rest: true });
  }

  // 这个页面发起的那次重写 {id, items, onDone, told, resolve}：每写完一章通知一次，活结束时放行等着的发起方。
  // 只重写一章时后端当它是单章写章（不出状态卡），所以这里看的是 write.job，不是上面只认连续写章的 job
  let rewrite = null;
  function followRewrite(j) {
    if (!rewrite || j?.id !== rewrite.id) return;
    for (const entry of j.detail.done.slice(rewrite.told)) {
      const item = rewrite.items.find((i) => i.chapterId === entry.chapter_id);
      if (item) rewrite.onDone(item);
    }
    rewrite.told = j.detail.done.length;
    if (j.state === "running") return;
    rewrite.resolve();
    rewrite = null;
  }
  watch(() => write.job.value, followRewrite);

  // items：按次序要重写的章 [{chapterId, idea}]；每章写完调 onDone(item)。某一章没写完（停止、出错）就停，后面的不动。
  // 这件活结束（或没能开始）才返回
  async function startRewrite(items, onDone) {
    if (on.value || write.active.value || !items.length) return;
    const started = await write.startItems(items.map((i) => ({ mode: "rewrite", chapterId: i.chapterId, idea: i.idea })));
    if (!started) return;
    await new Promise((resolve) => {
      rewrite = { id: started.id, items, onDone, told: 0, resolve };
      followRewrite(write.job.value);
    });
  }

  // 点"停止"：停掉当前这一章（存成写到一半），后面的不再写
  function stop() {
    if (!on.value || stopping.value) return;
    stopping.value = true;
    write.stop();
  }

  // ---- 聊天里画的东西 ----
  const nameOf = (c, position, title) => L.chapter(position ?? c?.position ?? "", title || c?.title || "");
  const writingChapter = () => list().find((c) => c.id === write.state.chapterId) ?? nextToWrite(list());
  const phaseOf = (j) => ({ running: "running", done: "done", stopped: "stopped" })[j.state] ?? "error";

  // 每章一个圆点（items），focus 是状态卡画在正中间的那个圆点的下标。
  // 重写只画被重写的那几章：这些章本来都是写完的，"✓"要等它们各自重写完才亮。
  // focus：正在写的章；停止后、两章之间的空隙（下一章还没出字）没有正在写的章，就取第一个没写完的；全写完了（写完的状态卡）取倒数第二个，这样两侧加中间刚好是最后三章。
  const dots = (j) => {
    const rewrite = !j.detail.rest;
    const ids = j.detail.items.map((i) => i.chapter_id);
    const shown = rewrite ? ids.map((id) => list().find((c) => c.id === id)).filter(Boolean) : list();
    const items = shown.map((c) => {
      let cur, done;
      if (rewrite) {
        const index = ids.indexOf(c.id);
        cur = j.state === "running" && index === j.detail.wrote;
        done = index < j.detail.wrote;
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
    const j = job.value;
    const phase = j ? phaseOf(j) : "idle";
    // 停止后不留状态卡（点停止的人已经知道停了，已写的章和写到一半的章在章表里看得到）；出错、中断和眼前写完的才留
    if (j && phase !== "stopped" && !(phase === "error" && onlyUpdateLeft(j)) && (phase !== "done" || watched.value === j.id)) {
      const { wrote, total } = j.detail;
      const rewrite = !j.detail.rest;
      const base = { kind: "run", phase, at: endedAt.value, dots: dots(j), message: phase === "error" ? (j.state === "failed" ? j.error : L.interrupted) : "" };
      if (phase === "running") {
        const c = writingChapter();
        return { ...base, title: L.writing(nameOf(c, write.state.position, write.state.title)), sub: L.progress(Math.min(wrote + 1, total), total, wrote), pct: progress(), stopping: stopping.value };
      }
      if (phase === "done") {
        const words = list().reduce((n, c) => n + wordCount(c.body ?? ""), 0);
        const reached = verdictOf(list().at(-1)?.check)?.kind === "ok";
        if (rewrite) return { ...base, title: L.rewriteDone(total), sub: L.doneSub(formatNumber(words), false) };
        return { ...base, title: L.done(list().length), sub: L.doneSub(formatNumber(words), reached) };
      }
      return { ...base, title: L.stopped, sub: rewrite ? L.rewriteStoppedSub(wrote) : L.stoppedSub(wrote) }; // 走到这里只剩出错、中断：标题沿用"已停止"，原因由 message 显示
    }
    if (write.active.value) return { kind: "single", title: L.writing(nameOf(writingChapter(), write.state.position, write.state.title)) };
    return null;
  });

  return { on, rewriting, start, startRewrite, stop, status };
}
