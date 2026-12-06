import { reactive, computed } from "vue";
import { ApiError, api, errorText } from "./api.js";
import { streamPost } from "./stream.js";

const PREPARE_TICK = 700; // 准备清单每隔多久多出一条：后端只发一次 prepare，进度是页面自己演的
const STOP_GRACE = 4000; // 点停止后等后端自己收尾（它存盘后才发 stopped）的最长时间，超时就直接断开

// 最近一次"停止"请求：停止是即发即弃的，页面重进后马上开新的一章时，旧的停止请求可能还在路上，
// 落地得比新的开始晚就会把新写的一章误停。所以开始前、结束后都等它落地。模块级：页面离开再回来是另一个实例。
let pendingStop = Promise.resolve();

// 一次流式写章的状态机：准备中 → 写作中 →（写完 / 中断 / 出错）。页面只读 state、调 start / stop。
// where() 返回开始写章时的 {novelId, vol, card}；handlers：
//   began({mode, chapterId, follow})        一开始调用（不论后端接不接受），页面据此换地址；
//   started({chapterId, position, follow})  收到后端的 start，新章的 id 和第几章定了；
//   follow 是 start 的选项（默认真）：连续写章时给假，页面停在原处不跟着换地址。
//   ended(result)            结束后调用，result = {kind:'done'|'stopped'|'error', chapterId, position, mode, follow, message?, summary?, proposed?, changeId?, check?, overLimit?, retry?}
//                            页面在这里重新取数据；ended 返回之前 state 还保持原样，所以页面不会闪空。
// 流结束后 state.phase 回到 idle：写出来的章从此以后由页面的数据负责显示。
// start 的返回值就是那份 result（ended 处理完之后）；页面中途离开、被 abort 时返回 undefined——连续写章靠它一章接一章。
export function useWriteSession(where, handlers) {
  const state = reactive({
    phase: "idle", // idle | prepare | writing
    mode: "",
    chapterId: null, // 要写的章：开始时由调用方给（待写章 / 已有的章），start 事件再确认
    position: null, // 第几章（给人看）
    title: "",
    text: "", // 到目前为止的正文（续写时包含已有的部分）
    target: null,
    steps: [],
    stepIndex: 0,
    error: null, // {message, retry}：上一次没有写成的原因
    compressing: false, // 正文超过硬上限，后端正在压缩一次
  });
  const active = computed(() => state.phase !== "idle");

  let at = null; // 这次写章属于哪张卡：页面中途换了卡，停止和中止仍然指向它
  let controller = null;
  let ticker = null;
  let stopTimer = null;
  let stopping = false;
  let epoch = 0; // 页面离开后，旧的结果不能再通知页面
  let discarding = null; // 正在等后端答复的丢弃请求

  const chaptersUrl = () =>
    `/novels/${encodeURIComponent(at.novelId)}/volumes/${encodeURIComponent(at.vol)}/cards/${encodeURIComponent(at.card)}/chapters`;

  function clearTimers() {
    clearInterval(ticker);
    clearTimeout(stopTimer);
    ticker = stopTimer = null;
  }

  // chapterId、position：要写的那一章（new 是待写章，continue / rewrite 是已有的）；seed：续写时已有的 {title, body}，正文接在它后面
  async function start({ mode, chapterId = null, position = null, idea = "", seed = null, follow = true }) {
    if (active.value) return;
    const mine = ++epoch;
    at = where();
    Object.assign(state, {
      phase: "prepare", mode, chapterId, position, title: seed?.title ?? "", text: seed?.body ?? "", target: null, steps: [], stepIndex: 0, error: null, compressing: false,
    });
    stopping = false;
    controller = new AbortController();
    handlers.began?.({ mode, chapterId, follow });
    await pendingStop;
    if (mine !== epoch) return; // 等停止落地期间页面离开了

    let end = null;
    const onEvent = ({ event, data }) => {
      if (event === "prepare") {
        state.steps = data.steps;
        ticker = setInterval(() => {
          if (state.stepIndex < state.steps.length - 1) state.stepIndex++;
        }, PREPARE_TICK);
      } else if (event === "start") {
        clearInterval(ticker);
        Object.assign(state, { phase: "writing", chapterId: data.chapter_id, position: data.position, target: data.target_words });
        handlers.started?.({ chapterId: data.chapter_id, position: data.position, follow });
      } else if (event === "title") state.title = data.text;
      else if (event === "token") state.text += data.text;
      else if (event === "compressing") state.compressing = true;
      else if (event === "compressed") state.compressing = false; // 压缩稿已存盘，页面在 ended 里重新取数据
      else if (event === "summary") end = { ...end, summary: data.text };
      else if (event === "proposed") end = { ...end, proposed: data }; // 写完后提的线记录、资源变化、新线候选的条数
      else if (event === "done") end = { ...end, kind: "done", chapterId: data.chapter_id, position: data.position, changeId: data.change_id, check: data.check, overLimit: !!data.over_limit };
      else if (event === "stopped") end = { ...end, kind: "stopped", chapterId: data.chapter_id, position: data.position };
      else if (event === "error") end = { ...end, kind: "error", chapterId: data.chapter_id, position: data.position, message: data.message, chars: data.chars };
      // 压缩失败或压缩稿更长时后端不发 compressed：写章一结束提示就要收掉
      if (event === "done" || event === "stopped" || event === "error") state.compressing = false;
    };

    try {
      // 等停止落地期间点了停止：不再发起（已经 abort 的 signal 不会让 fetchEventSource 取消请求）
      if (!controller.signal.aborted) {
        await streamPost(chaptersUrl() + "/write", { mode, chapter_id: chapterId ?? undefined, idea: idea || undefined }, { onEvent, signal: controller.signal });
      }
    } catch (e) {
      // 开流前被拒绝（卡已完成、章不存在）是 ApiError，带后端的中文说明；其余是连接断了
      end ??= { kind: "error", message: e instanceof ApiError ? errorText(e) : "连接中断了，请重试" };
    } finally {
      clearTimers();
      controller = null;
    }
    if (discarding) await discarding.catch(() => {}); // 丢弃要是成功了会让 epoch 变，丢弃失败则照常收尾
    if (mine !== epoch) return; // 页面已经离开：abort() 做过善后了

    // 流没发结束事件就断了：自己点的停止算停止，否则是连接断了
    end = end?.kind ? end : { ...end, kind: stopping ? "stopped" : "error", message: "连接中断了，已写的部分保留着" };
    const result = { ...end, chapterId: end.chapterId ?? state.chapterId, position: end.position ?? state.position, mode, follow, retry: retryOf(end, { mode, chapterId, idea }) };
    state.error = result.kind === "error" ? { message: result.message, retry: result.retry } : null;
    try {
      if (stopping) await pendingStop; // 页面重新取数据前先等后端存好盘
      await handlers.ended?.(result);
    } finally {
      state.compressing = false;
      state.phase = "idle";
    }
    return result;
  }

  // 出错后"重试"要做什么：已经有半章存着就接着写，否则原样再来一次
  function retryOf(end, original) {
    if (end.kind !== "error") return null;
    const hasPartial = (end.chars ?? (state.text.trim() ? 1 : 0)) > 0 && state.chapterId != null;
    return hasPartial ? { mode: "continue", chapterId: state.chapterId } : original;
  }

  // 点"停止"：先让后端停（它存好盘才发 stopped，结果以那个事件为准）；久等不到就直接断开。
  // 准备阶段后端还没写任何东西，没有"存盘后的 stopped"可等，直接断开
  function stop() {
    if (!active.value || stopping) return;
    stopping = true;
    pendingStop = api("POST", chaptersUrl() + "/stop").catch(() => {});
    if (state.phase === "prepare") controller?.abort();
    else stopTimer = setTimeout(() => controller?.abort(), STOP_GRACE);
  }

  // 离开页面：不等结果，直接断开并让后端停
  function abort() {
    if (!active.value) return;
    epoch++;
    pendingStop = api("POST", chaptersUrl() + "/stop").catch(() => {});
    controller?.abort();
    clearTimers();
    state.phase = "idle";
  }

  // 丢弃：让后端停下并丢掉这次写的内容（新章删掉，重写、续写恢复原样），成功后才收尾。
  // 等后端答复期间流里的"stopped"会到，所以收尾放在答复之后；失败要让页面留在原地，错误抛给调用方。
  // 新章还在准备、没有章 id 时后端没写过任何东西，按普通的离开处理
  async function discard() {
    if (!active.value) return;
    if (state.chapterId == null) return abort();
    discarding = api("POST", chaptersUrl() + "/discard", { chapter_id: state.chapterId });
    try {
      await discarding;
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 400)) throw e; // 400：这一章已经不在写了，没有要丢的，照常离开
    } finally {
      discarding = null;
    }
    epoch++;
    controller?.abort();
    clearTimers();
    state.phase = "idle";
  }

  const clearError = () => (state.error = null);

  return { state, active, start, stop, abort, discard, clearError };
}
