import { ref } from "vue";
import { api, errorText } from "./api.js";
import { readStored, writeStored } from "./storage.js";

const AUTO_KEY = "novel-platform.flow.auto.";
// 记住"这个对话（书 + scope）已经自动开始过流程"：用户中途放弃后，刷新页面不该又被拉起来。
// 世界观和每一卷各记各的，所以 key 要带 scope。localStorage 不可用时只靠本次页面生命周期内的 Set
const attempted = new Set();
const remembered = (key) => !!readStored(AUTO_KEY + key);
const remember = (key) => writeStored(AUTO_KEY + key, "1");

// 一条补完流程（flows 接口）在对话里的样子：暂停卡、走完的确认卡、出错行，都混进 chat 的消息流。
// chat 是 useChatSession 的返回（用它的 add / remove）；where() 返回 {novelId, scope}；handlers.changed() 内容可能被改了；
// handlers.done(res) 流程走完（res 带 results 和 next），调用方要换页面时用。
// 流程是同步 HTTP（调模型要几十秒）：请求期间对话里放一行"AI 正在写…"，输入区由调用方按 busy 锁住。
export function useFlowSession(chat, where, handlers) {
  const busy = ref(false);
  const paused = ref(null); // 后端停在哪：{kind:'question'|'error', mustAsk}；null 是没有进行中的流程
  const waitingIdea = ref(null); // "AI 带我走"在等用户说一句：存着要做的任务队列
  let current = null; // 正在等回答的问题卡（"剩下的你来定"要把它折起来）
  let epoch = 0; // 换了对话后，旧请求的结果不能再写进来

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
    current = null;
    if (res.pending && res.kind === "error") {
      failed(res.message, () => reply({ action: "retry" }), () => reply({ action: "discard" }));
    } else if (res.pending) {
      const progress = `第 ${res.index + 1} 站 / 共 ${res.tasks.length} 站：${res.title}`;
      current = chat.add({ kind: "card", reply: null, payload: { type: "question", source: "flow", card: res.card, progress } });
    } else if (res.done) {
      chat.add({ kind: "card", reply: null, payload: { type: "confirm", source: "flow", ...res.next } });
      handlers.done?.(res);
    }
  }

  // 成功返回 true
  async function run(label, call, onRejected) {
    const mine = epoch;
    busy.value = true;
    const status = chat.add({ kind: "note", text: label });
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
      failed(errorText(e), onRejected ? null : () => run(label, call, onRejected));
      return false;
    } finally {
      if (mine === epoch) busy.value = false;
    }
  }

  const reply = (action, onRejected) =>
    run("AI 正在写…", () => api("POST", url("reply", true), action), onRejected);

  function start(queue, idea = "") {
    waitingIdea.value = null;
    return run("AI 正在准备第一个问题…", () => api("POST", url("start"), { scope: where().scope, queue, idea }));
  }

  // 换了对话（页面、书）后调：丢掉上一个对话的流程状态，旧请求的结果也不再采用。返回新的 epoch
  function reset() {
    busy.value = false;
    paused.value = null;
    waitingIdea.value = null;
    current = null;
    return ++epoch;
  }

  // 重置并还原后端停着的那一张；没有流程的对话只需要 reset
  async function resume() {
    const mine = reset();
    try {
      const res = await api("GET", url("pending", true));
      if (mine === epoch) show(res);
    } catch (e) {
      if (mine === epoch) failed(errorText(e), resume);
    }
  }

  // 新书第一次进世界观页、新卷第一次进整卷页：自动开始一次。先 resume 过（没有进行中的流程）才会调到这里。
  // visit 有值时是"每次进入都开始一次"（新故事卡页）：只在本次进入内防重复，不记进 localStorage，下次进入照常开始。
  async function autoStart(queue, visit = "") {
    const { novelId, scope } = where();
    const key = visit ? `${novelId}:${scope}:${visit}` : `${novelId}:${scope}`;
    if (paused.value || attempted.has(key) || (!visit && remembered(key))) return;
    attempted.add(key);
    if ((await start(queue)) && !visit) remember(key);
  }

  // ---- 对话里的卡 ----
  function answer(card, value) {
    card.reply = value;
    if (card.payload.type === "confirm") return;
    const action = value.skip ? { action: "skip" } : { action: "answer", answers: value.answers };
    return reply(action, () => (card.reply = null));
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
    return reply({ action: "rest_auto" }, () => (card.reply = null));
  }
  function self() {
    waitingIdea.value = null;
  }
  // 等着的那一句话发出去：成为流程的 idea，不走聊天 agent
  function sendIdea(text) {
    if (text) chat.add({ kind: "user", text });
    return start(waitingIdea.value, text);
  }

  return { busy, paused, waitingIdea, reset, resume, autoStart, answer, walk, rest, self, sendIdea };
}
