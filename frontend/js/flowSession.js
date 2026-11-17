import { ref } from "vue";
import { api, errorText } from "./api.js";
import { takePendingIdea } from "./pendingIdea.js";
import { readStored, writeStored } from "./storage.js";

const AUTO_KEY = "novel-platform.flow.auto.";
// 记住"这个对话（书 + scope）已经自动开始过流程"：用户中途放弃后，刷新页面不该又被拉起来。
// 世界观和每一卷各记各的，所以 key 要带 scope。localStorage 不可用时只靠本次页面生命周期内的 Set
const attempted = new Set();
const remembered = (key) => !!readStored(AUTO_KEY + key);
const remember = (key) => writeStored(AUTO_KEY + key, "1");

// 一条补完流程（flows 接口）在对话里的样子：暂停卡、走完的确认卡、出错行，都混进 chat 的消息流。
// chat 是 useChatSession 的返回（用它的 add / remove）；where() 返回 {novelId, scope}；handlers.changed() 内容可能被改了；
// handlers.done(res) 流程走完（res 带 results 和 next），调用方要换页面时用；
// handlers.beforeAutoStart() 可选，自动开始前先放一张卡等用户处理完（只在真的要自动开始时调，刷新后被记录挡掉的不调）。
// 流程是同步 HTTP（调模型要几十秒）：请求期间对话里放一行"AI 正在写"（note.live，画成细行），输入区由调用方按 busy 锁住。
// 问题卡一出现这一行就撤了：等回答时卡本身就是当前一站。
export function useFlowSession(chat, where, handlers) {
  const busy = ref(false);
  const paused = ref(null); // 后端停在哪：{kind:'question'|'error', mustAsk}；null 是没有进行中的流程
  const waitingIdea = ref(null); // "AI 带我走"在等用户说一句：存着要做的任务队列
  let current = null; // 正在等回答的问题卡（"剩下的你来定"要把它折起来）
  let stopped = null; // 后端停着的那次暂停的内容（折起问题卡后，"继续"要凭它把卡重新放出来）
  let resumeOffer = null; // "继续吗"那张确认卡；流程被聊天 agent 往下带了之后它就过时了（见 take）
  let epoch = 0; // 换了对话后，旧请求的结果不能再写进来
  let prefill = ""; // 自动开始时带来的想法：放进接下来出现的第一张问题卡，只用一次

  const url = (tail, withScope = false) => {
    const { novelId, scope } = where();
    return `/novels/${encodeURIComponent(novelId)}/flows/${tail}` + (withScope ? `?scope=${encodeURIComponent(scope)}` : "");
  };

  // again 缺省时不给"重试"：答题被拒绝后问题卡会重新展开，用户直接再答一次就是重试
  function failed(text, again, discard) {
    const row = chat.add({ kind: "error", text });
    if (again) row.onRetry = () => (chat.remove(row), again());
    if (discard) row.onDiscard = () => (chat.remove(row), discard());
  }

  function show(res) {
    paused.value = res.pending ? { kind: res.kind, mustAsk: res.must_ask } : null;
    stopped = res.pending ? res : null;
    current = null;
    if (res.pending && res.kind === "error") {
      failed(res.message, () => reply({ action: "retry" }), () => reply({ action: "discard" }));
    } else if (res.pending) {
      const station = { task: res.task, no: res.index + 1, total: res.tasks.length, title: res.title, next: res.tasks[res.index + 1]?.title };
      current = chat.add({ kind: "card", reply: null, payload: { type: "question", source: "flow", card: res.card, station, prefill } });
      prefill = "";
    } else if (res.done) {
      chat.add({ kind: "card", reply: null, payload: { type: "confirm", source: "flow", ...res.next } });
      handlers.done?.(res);
    }
  }

  // 成功返回 true
  // station：已知这次在写哪一站时给 {no, title}，细行上会带站号和站名
  async function run(label, call, onRejected, station) {
    const mine = epoch;
    busy.value = true;
    const status = chat.add({ kind: "note", live: true, station, text: station ? `${label} ${station.title}` : label });
    try {
      const res = await call();
      if (mine !== epoch) return false;
      chat.remove(status);
      show(res);
      handlers.changed();
      return true;
    } catch (e) {
      if (mine !== epoch) return false;
      chat.remove(status);
      onRejected?.();
      failed(errorText(e), onRejected ? null : () => run(label, call, onRejected, station));
      return false;
    } finally {
      if (mine === epoch) busy.value = false;
    }
  }

  const reply = (action, onRejected, station) =>
    run("AI 正在写", () => api("POST", url("reply", true), action), onRejected, station);

  function start(queue, idea = "") {
    waitingIdea.value = null;
    return run("AI 正在准备第一个问题", () => api("POST", url("start"), { scope: where().scope, queue, idea }));
  }

  // 换了对话（页面、书）后调：丢掉上一个对话的流程状态，旧请求的结果也不再采用。返回新的 epoch
  function reset() {
    busy.value = false;
    paused.value = null;
    waitingIdea.value = null;
    current = null;
    stopped = null;
    resumeOffer = null;
    return ++epoch;
  }

  // 新书第一次进世界观页、新故事卡页等：自动开始一次。有进行中的流程时不会调到这里。返回有没有真的开始（被记录挡掉返回 false）。
  // visit 有值时是"每次进入都开始一次"（新故事卡页）：只在本次进入内防重复，不记进 localStorage，下次进入照常开始。
  async function autoStart(queue, visit = "") {
    const { novelId, scope } = where();
    const key = visit ? `${novelId}:${scope}:${visit}` : `${novelId}:${scope}`;
    if (paused.value || attempted.has(key) || (!visit && remembered(key))) return false;
    attempted.add(key);
    const mine = epoch;
    await handlers.beforeAutoStart?.();
    if (mine !== epoch) return true;
    if ((await start(queue)) && !visit) remember(key);
    return true;
  }

  // 一句话加一张确认卡：主按钮做 onYes，次按钮"先不用"什么都不做。卡只是个建议，不锁输入框（和走完的确认卡一样）
  function offerCard(text, label, onYes) {
    return chat.add({
      kind: "card",
      reply: null,
      payload: {
        type: "confirm",
        source: "flow",
        text,
        primary: { label, action: "local" },
        secondary: { label: "先不用", action: "local" },
        onPick: (which) => which === "primary" && onYes(),
      },
    });
  }

  // 聊天一打开，按"这个页面对应的东西现在是什么情况"决定放什么（每次打开只调一次；关掉聊天就清空，所以"先不用"不用另外记）。
  // opening：{auto 要不要自动开始, queue 要做的任务, visit, offer: {ask:{text,label}, resume:{text(title),label}|null}|null}。
  //   后端停着的流程：auto 或没有 offer.resume 时直接还原；否则问"继续吗"。
  //   没有停着的：auto 就自动开始；没开始（没要求或被记录挡掉）且有 offer 就问"现在补吗"。
  async function open({ auto = false, queue = [], visit = "", offer = null }) {
    const mine = epoch;
    // 点台词带来的想法只在第 1 站第一张问题卡（自动开始的或恢复出的）上用；不管用没用上，每次打开都在这里清掉
    const idea = takePendingIdea(where().novelId);
    let res;
    try {
      res = await api("GET", url("pending", true));
    } catch (e) {
      if (mine === epoch) failed(errorText(e), () => open({ auto, queue, visit, offer }));
      return;
    }
    if (mine !== epoch) return;
    if (res.pending) {
      if (auto || !offer?.resume) {
        // 恢复出来的第 1 站问题卡同样带入想法；别的站、别的情况丢弃
        if (res.kind === "question" && res.task === "core" && res.index === 0) prefill = idea;
        show(res);
        prefill = "";
      } else resumeOffer = offerCard(offer.resume.text(res.title), offer.resume.label, () => show(res));
      return;
    }
    if (auto) {
      prefill = idea;
      const started = await autoStart(queue, visit);
      prefill = "";
      if (started) return;
    }
    if (mine === epoch && offer) offerCard(offer.ask.text, offer.ask.label, () => start(queue));
  }

  // ---- 对话里的卡 ----
  function answer(card, value) {
    card.reply = value;
    // 确认卡不是流程的问题：没有 onPick 的（走完后的"下一步"）点完不用告诉后端
    if (card.payload.onPick || card.payload.type === "confirm") return card.payload.onPick?.(value);
    const action = value.skip ? { action: "skip" } : { action: "answer", answers: value.answers };
    return reply(action, () => (card.reply = null));
  }

  // 用户没回答、直接在输入框说话：问题卡折起来（不是回答，流程仍停在原处），再问一句要不要继续
  function fold() {
    const card = current;
    if (!card || card.reply !== null || paused.value?.kind !== "question") return;
    const res = stopped;
    card.reply = { folded: true };
    current = null;
    resumeOffer = offerCard(`上次补到“${res.title}”还没补完，继续吗？`, "继续", () => show(res));
  }

  // 聊天 agent 替作者答了问题卡：流程已往下走，像点完卡上的"我来填"那样展示下一步；那张"继续吗"不再有意义
  function take(res) {
    if (resumeOffer) chat.remove(resumeOffer);
    resumeOffer = null;
    show(res);
    handlers.changed();
  }

  // ---- "交给 AI"三项 ----
  function walk(queue) {
    if (paused.value) return chat.add({ kind: "note", text: "有一次补完正在进行，先处理它" });
    if (!queue.length || waitingIdea.value) return;
    chat.add({ kind: "ai", text: "有什么想跟我说的吗？" });
    waitingIdea.value = queue;
  }
  function rest() {
    const card = current;
    if (!card || paused.value?.kind !== "question" || paused.value.mustAsk) return;
    card.reply = { rest: true };
    // 交给 AI 之后写的一定是下一站
    const { station } = card.payload;
    const next = station?.next ? { no: station.no + 1, title: station.next } : undefined;
    return reply({ action: "rest_auto" }, () => (card.reply = null), next);
  }
  function self() {
    waitingIdea.value = null;
  }
  // 等着的那一句话发出去：成为流程的 idea，不走聊天 agent
  function sendIdea(text) {
    if (text) chat.add({ kind: "user", text });
    return start(waitingIdea.value, text);
  }

  return { busy, paused, waitingIdea, reset, open, fold, take, answer, walk, rest, self, sendIdea };
}
