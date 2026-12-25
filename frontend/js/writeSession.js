import { computed, reactive, ref, watch } from "vue";
import { ApiError, errorText } from "./api.js";
import { LABELS } from "./labels.js";
import { cardJob, dismissJob, liveOf, resumeJob, startWrite, stopJob } from "./stores/jobs.js";

const PREPARE_TICK = 700; // 准备清单每隔多久多出一条：后端只说"在准备"，进度是页面自己演的
const KIND = "write"; // 写章这种活在后端的名字

// 这件写章的活是不是"连续写几章"（把剩下的都写完，或一次重写几章）；否则是只写一章
export const isRun = (job) => Boolean(job) && (job.detail.rest || job.detail.total > 1);
// 正文都写完了，只差最后一章写完后的更新：不算没写完，章页自己会提示补做
export const onlyUpdateLeft = (job) => job.step === "after" && job.detail.wrote + 1 >= job.detail.total;

// 这张卡的写章：章在后台写，这里只是看着后端那件活（stores/jobs.js），所以离开页面照样写，回来接着看。
// 页面只读 state、调 start / stop。where() 返回现在的 {novelId, card}；handlers：
//   began({mode, chapterId, follow})        开始写的请求发出前调用（不论后端接不接受），页面据此换地址；
//   started({chapterId, position, follow})  一章开始出正文了，章 id 和第几章定了；
//   follow：这件活是不是这个页面刚发起的单章写章（页面跟着它换地址）；连续写章、回来时已经在写的都是假；
//   ended(result)  一章写完、或这件活停了、出错了之后调用，
//                  result = {kind:'done'|'stopped'|'error', chapterId, position, mode, follow, message?, summary?, proposed?, changeId?, check?, overLimit?}
//                  页面在这里重新取数据；ended 返回之前 state 还保持这一章写完时的样子，所以页面不会闪空。
// 没有活在写时 state.phase 是 idle：写出来的章由页面的数据负责显示。
export function useWriteSession(where, handlers) {
  const job = computed(() => cardJob(where().card, KIND));
  const running = computed(() => job.value?.state === "running");
  const opening = ref(null); // 开始的请求还没回来：先按要写的那一章摆出"准备中"
  const frozen = ref(null); // 一章刚结束、页面还在重新取数据：先留着它结束时的样子
  const dismissed = ref(null); // 作者点掉了哪件活的出错提示
  const refused = ref(null); // 开始的请求被后端拒绝的原因
  const stepIndex = ref(0);

  const shown = computed(() => {
    if (frozen.value) return frozen.value;
    if (running.value) {
      const { detail, step } = job.value;
      const live = liveOf(job.value);
      return {
        phase: !step || step === "prepare" ? "prepare" : "writing",
        mode: detail.mode ?? "",
        chapterId: detail.chapter_id ?? null,
        position: detail.position ?? null,
        title: live?.title ?? "",
        text: live?.text ?? "",
        target: detail.target_words ?? null,
        compressing: step === "compressing",
      };
    }
    if (opening.value) return { phase: "prepare", target: null, compressing: false, ...opening.value };
    return { phase: "idle", mode: "", chapterId: null, position: null, title: "", text: "", target: null, compressing: false };
  });

  // 上一次没有写成的原因 {message, retry()}：出错、上次软件关掉时没写完（连续写章的由状态卡说，不在这里）
  const error = computed(() => {
    if (refused.value) return refused.value;
    const j = job.value;
    if (!j || isRun(j) || j.id === dismissed.value || !["failed", "interrupted"].includes(j.state) || onlyUpdateLeft(j)) return null;
    return { message: j.state === "failed" ? j.error : LABELS.run.interrupted, retry: () => resume(j) };
  });

  const state = reactive({
    phase: computed(() => shown.value.phase),
    mode: computed(() => shown.value.mode),
    chapterId: computed(() => shown.value.chapterId),
    position: computed(() => shown.value.position),
    title: computed(() => shown.value.title),
    text: computed(() => shown.value.text), // 到目前为止的正文（续写时包含已有的部分）
    target: computed(() => shown.value.target),
    steps: LABELS.run.prepareSteps,
    stepIndex,
    error,
    compressing: computed(() => shown.value.compressing), // 正文超过硬上限，后端正在压缩一次
  });
  const active = computed(() => state.phase !== "idle");

  let ticker = null;
  watch(
    () => state.phase === "prepare",
    (preparing) => {
      clearInterval(ticker);
      stepIndex.value = 0;
      if (preparing) ticker = setInterval(() => stepIndex.value < state.steps.length - 1 && stepIndex.value++, PREPARE_TICK);
    },
  );

  // ---- 看着这件活，到点通知页面 ----
  const follows = new Map(); // 活 id -> 这个页面发起它时说的 follow
  let seen = { id: null, done: 0, started: null, running: false }; // 这件活已经通知到哪了
  let queue = Promise.resolve(); // ended 一个一个来：上一章的收尾没做完，不能开始下一章的

  const where1 = (entry, j) => ({ chapterId: entry.chapter_id ?? null, position: entry.position ?? null, mode: j.detail.mode, follow: follows.get(j.id) ?? false });

  function notifyEnded(result, snapshot) {
    queue = queue.then(async () => {
      frozen.value = snapshot;
      try {
        await handlers.ended?.(result);
      } catch {
        // 页面收尾出错不该卡住后面的通知
      } finally {
        frozen.value = null;
      }
    });
  }

  watch(
    job,
    (j) => {
      if (!j) return void (seen = { id: null, done: 0, started: null, running: false });
      // 第一次见到这件活：它之前写完的章不是在这个页面眼前写完的，不补通知
      if (j.id !== seen.id) seen = { id: j.id, done: follows.has(j.id) ? 0 : j.detail.done.length, started: null, running: false };
      const live = liveOf(j);
      const snapshot = { phase: "writing", mode: j.detail.mode ?? "", chapterId: j.detail.chapter_id ?? null, position: j.detail.position ?? null, title: live?.title ?? "", text: live?.text ?? "", target: j.detail.target_words ?? null, compressing: false };
      if (j.state === "running") {
        seen.running = true;
        if (j.step === "writing" && seen.started !== j.detail.chapter_id) {
          seen.started = j.detail.chapter_id;
          handlers.started?.({ chapterId: j.detail.chapter_id, position: j.detail.position, follow: follows.get(j.id) ?? false });
        }
      }
      for (const entry of j.detail.done.slice(seen.done)) {
        notifyEnded({ ...where1(entry, j), kind: "done", summary: entry.summary, proposed: entry.proposed, changeId: entry.change_id, check: entry.check, overLimit: Boolean(entry.over_limit) }, { ...snapshot, chapterId: entry.chapter_id, position: entry.position });
      }
      seen.done = j.detail.done.length;
      if (j.state !== "running" && seen.running) {
        seen.running = false;
        if (j.state !== "done") {
          const kind = j.state === "stopped" ? "stopped" : "error";
          notifyEnded({ ...where1(j.detail, j), kind, message: j.state === "failed" ? j.error : LABELS.run.interrupted, changeId: j.detail.change_id ?? undefined }, snapshot);
        }
      }
    },
    { immediate: true },
  );

  // 开始或接着一件写章的活：send() 发请求、返回那件活。at 是请求回来之前先摆出来的那一章（seed 是续写时已有的 {title, body}）；
  // quiet 为真时被拒绝了不在这里提示
  async function launch(send, { mode = "new", chapterId = null, position = null, seed = null }, { follow = false, quiet = false } = {}) {
    if (active.value) return null;
    refused.value = null;
    opening.value = { mode, chapterId, position, title: seed?.title ?? "", text: seed?.body ?? "" };
    handlers.began?.({ mode, chapterId, follow });
    try {
      const started = await send();
      follows.set(started.id, follow);
      return started;
    } catch (e) {
      // 开始前被拒绝（没有可写的章、这张卡正有别的活）是 ApiError，带后端的中文说明；其余是没连上
      const message = e instanceof ApiError ? errorText(e) : "连接中断了，请重试";
      if (!quiet) refused.value = { message, retry: () => launch(...arguments) };
      await handlers.ended?.({ kind: "error", chapterId, position, mode, follow, message });
      return null;
    } finally {
      opening.value = null;
    }
  }

  // items：[{mode, chapterId, idea}]；rest 为真是写完它们接着把剩下的章都写完
  function startItems(items, { rest = false, follow = false, position = null, seed = null } = {}) {
    const { novelId, card } = where();
    const body = items.map((i) => ({ mode: i.mode, chapter_id: i.chapterId ?? undefined, idea: i.idea || undefined }));
    return launch(() => startWrite(novelId, card, body, rest), { ...items[0], position, seed }, { follow, quiet: rest || items.length > 1 });
  }

  // 写一章。chapterId、position：要写的那一章（new 是待写章，continue / rewrite 是已有的）；seed：续写时已有的 {title, body}
  const start = ({ mode, chapterId = null, position = null, idea = "", seed = null, follow = true }) =>
    startItems([{ mode, chapterId, idea }], { follow, position, seed });

  // 接着一件没写完的活：该接着写、重写还是只补更新，后端按那一章的现状定
  function resume(j) {
    const { novelId } = where();
    return launch(() => resumeJob(novelId, j.id), { mode: j.detail.mode, chapterId: j.detail.chapter_id, position: j.detail.position }, { follow: true });
  }

  // 点"停止"：后端把已写的存好才算停下，结果从事件流来
  function stop() {
    if (running.value) stopJob(where().novelId, job.value.id);
  }

  // 出错提示点了"放弃本次"：被拒绝的只是收起；一件活留下的结果让后端也别留着了，下次进来才不会再提示
  function clearError() {
    refused.value = null;
    const j = job.value;
    if (!j || !["failed", "interrupted"].includes(j.state)) return;
    dismissed.value = j.id;
    dismissJob(where().novelId, j.id);
  }

  return { job, state, active, start, startItems, stop, clearError };
}
