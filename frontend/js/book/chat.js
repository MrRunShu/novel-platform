import { computed, reactive, shallowReactive } from "vue";
import { apiStream, inSession } from "../api.js";
import { mergeRows, toRow, waitingCard } from "./chatRows.js";
import { CHAT } from "./labels.js";

const AGAIN = 1200; // 毫秒：回复还在后台写、这里却没在听时，隔这么久看一次写完没有

/**
 * 一本书里和 AI 的对话：在看哪一个、说过什么、正在回的那一句。组件收起、换页都不影响它，回复接着收。
 * at() 给他现在在哪一页（world、card:…），每句话都带着；kept 是记在浏览器里的 { id 在看哪个对话, aside 他说先不用的那张确认卡 }。
 *   state   { id（空 = 还没说过话的新对话）, state, error, reply 正在回复, question 停下来问的那张卡, usedTokens, compacting, spoken 他说过几句话 }
 *   rows    一行一行的记录；confirm 是摆出来等他点头的那张卡
 *   respond({ why, review_id })  他在左边做完一件事，请 AI 主动接一句。没有可说的就什么都不发生
 *   say(文字, { quote, notes, skills 指定的 [{ id, name }], queued })  answer(卡, 回答)   后端收下了就算完，不等回复完
 */
export function openChat(book, { at, kept }) {
  const state = shallowReactive({ id: "", state: "ready", error: "", reply: null, question: null, usedTokens: 0, compacting: false, spoken: 0 });
  const rows = shallowReactive([]);
  let listening = null; // 正听着的那一次回复
  let timer = 0;
  let count = 0;
  let started = null; // 正在找该看哪个对话的那一次
  let making = null; // 正在开新对话的那一次
  const newId = () => `r${++count}`;
  const url = (tail = "", id = state.id) => `/chat/${id}${tail}`;

  // ---- 看哪一个对话 ----

  function leave() {
    listening?.abort();
    listening = null;
    clearTimeout(timer);
  }
  function enter(id) {
    kept.value = { ...kept.value, id };
    inSession(id);
    state.id = id;
  }
  function show(id) {
    leave();
    asked = null;
    rows.splice(0);
    enter(id);
    Object.assign(state, { state: id ? "loading" : "ready", error: "", reply: null, question: null, usedTokens: 0, compacting: false });
    return id ? reload() : null;
  }
  // 重读记录。正听着回复时不读：那几行正在长，说完了再读一遍对上
  async function reload() {
    const { id } = state;
    clearTimeout(timer);
    if (!id || listening) return;
    try {
      const now = await book.get(url());
      if (id !== state.id || listening) return;
      if (!now.busy || !rows.length) rows.splice(0, rows.length, ...mergeRows(rows, now.messages, newId)); // 还在写：先留着已经出来的半句
      Object.assign(state, { state: "ready", error: "", reply: now.busy ? state.reply || {} : null, question: now.pending, usedTokens: now.used_tokens });
      if (now.busy) timer = setTimeout(reload, AGAIN);
    } catch (e) {
      if (id !== state.id) return;
      if (state.reply) timer = setTimeout(reload, AGAIN); // 断网了，说到一半的话还在后台写
      else Object.assign(state, { state: "error", error: e.message });
    }
  }
  const start = () => (started = findFirst());
  async function findFirst() {
    await book.sessions.load();
    const all = book.sessions.data || [];
    if (!all.length) await ensure(); // 他也许只点页面、不说话：先开一个，AI 干完活的交代才有地方放
    return show(all.some((s) => s.id === kept.value.id) ? kept.value.id : all[0]?.id || state.id);
  }
  // 对话多了、少了、改了名：办完再读一遍单子
  async function listed(work) {
    const made = await work;
    await book.sessions.load();
    return made;
  }
  const ensure = () => (state.id ? null : (making ||= make().finally(() => (making = null)))); // 几处同时要，只开一个
  async function make() {
    const { id } = await listed(book.change("POST", "/chat-sessions", { started_on: at() }));
    enter(id);
  }

  // ---- 说话，收回复 ----

  // 正在长的那一行；逐字来得很密，攒着一帧画一次
  let growing = null;
  let waiting = "";
  function draw() {
    if (growing && waiting) growing.text += waiting;
    waiting = "";
  }
  function grow(text) {
    if (!growing) rows.push((growing = reactive({ id: newId(), kind: "ai", text: "", streaming: true })));
    if (!waiting) requestAnimationFrame(draw);
    waiting += text;
  }
  function settle() {
    draw();
    if (growing) growing.streaming = false;
    growing = null;
  }

  const on = {
    notice(data) {
      if (!rows.some((r) => r.uuid === data.uuid)) rows.push({ ...toRow({ role: "notice", ...data }), id: newId() });
    },
    token: ({ text }) => {
      if (state.reply.text) state.reply = { stopping: state.reply.stopping }; // 开口说话了，「正在读取」这种字收掉
      grow(text);
    },
    working: ({ tool }) => {
      settle();
      state.reply = { ...state.reply, text: CHAT.working[tool] || CHAT.workingOn };
    },
    card: (card) => (state.question = card),
    proposed: () => book.refreshSoon(),
    error: ({ message }) => rows.push({ id: newId(), kind: "error", text: message, retry: true }),
  };
  function take(name, data) {
    if (on[name]) return on[name](data);
    const row = toRow({ role: "event", event: name, data });
    if (!row) return;
    settle();
    rows.push({ ...row, id: newId() });
    book.refreshSoon(); // AI 改了书、开了活
  }
  async function follow(events, mine) {
    let last = "";
    for await (const [name, data] of events) {
      if (listening !== mine) return;
      last = name;
      take(name, data);
    }
    if (listening !== mine) return;
    settle();
    listening = null;
    if (last !== "error") await reload(); // 没说完就断了的，读记录时会接着等。出错的那一行只在这里，读一遍就没了
    else state.reply = null;
    book.sessions.load();
    book.refreshSoon();
  }
  async function post(tail, body) {
    const mine = new AbortController();
    const { id } = state;
    const events = await apiStream(`/novels/${book.id}${url(tail)}`, { page_scope: at(), ...body }, mine.signal);
    if (!events) return null;
    if (state.id !== id) return mine.abort(); // 等的时候他换到别的对话去了：后台照样回，回来再看
    clearTimeout(timer);
    listening = mine;
    state.question = null;
    state.reply = {};
    return () => follow(events, mine);
  }

  let asked = null; // 最近一次请它主动接的话；他自己说了话就清掉
  async function respond(what) {
    await started?.catch(() => {});
    await ensure();
    const receive = await post("/respond", what);
    if (!receive) return;
    asked = what;
    rows.splice(0, rows.length, ...rows.filter((r) => r.kind !== "error"));
    receive();
  }
  async function say(text, { quote = null, notes = [], skills = [], retry = false, queued = false } = {}) {
    await started?.catch(() => {}); // 刚打开书就说话：等它定下看哪个对话，不然这句会被换掉
    await ensure();
    const receive = await post("", { text, quote, notes, retry, skills: skills.map((x) => x.id) });
    if (!receive) return;
    spoke();
    if (retry) rows.splice(0, rows.length, ...rows.filter((r) => r.kind !== "error"));
    else rows.push({ id: newId(), kind: "author", text, quote: quote?.text, skills, queued });
    receive();
  }
  async function answer(card, { key, text = "" }) {
    const receive = await post("/answer", { id: card.id, key, text });
    if (!receive) return;
    spoke();
    receive();
  }
  const spoke = () => ((asked = null), state.spoken++);

  // ---- 一个对话上的别的事 ----

  function retry() {
    if (asked) return respond(asked);
    const { text, skills } = rows.findLast((r) => r.kind === "author");
    return say(text, { retry: true, skills });
  }
  async function stop() {
    state.reply = { ...state.reply, stopping: true };
    await book.change("POST", url("/stop"));
    if (!listening) reload();
  }
  async function compact() {
    state.compacting = true;
    try {
      await book.change("POST", url("/compact"));
      await reload();
    } finally {
      state.compacting = false;
    }
  }
  // 返回没退掉的几处
  async function rewind({ uuid }) {
    const { kept: left } = await book.change("POST", url("/rewind"), { uuid });
    await reload();
    return left;
  }
  async function fork({ uuid }) {
    const made = await listed(book.change("POST", url("/fork"), { uuid }));
    await show(made.id);
  }
  async function remove(id) {
    await listed(book.change("DELETE", `/chat-sessions/${id}`));
    if (id === state.id) await start();
  }

  // 哪一张确认卡：他说第几句话以后摆出来的
  const asideKey = computed(() => `${state.id}/${rows.slice(0, rows.findLastIndex((r) => r.kind === "card")).filter((r) => r.kind === "author").length}`);
  return {
    state,
    rows,
    confirm: computed(() => (kept.value.aside === asideKey.value ? null : waitingCard(rows))),
    putAside: () => (kept.value = { ...kept.value, aside: asideKey.value }),
    start,
    show,
    reload,
    say,
    respond,
    answer,
    retry,
    stop,
    compact,
    rewind,
    fork,
    rename: (id, title) => listed(book.change("PUT", `/chat-sessions/${id}`, { title })),
    remove,
    search: (word) => book.get(`/chat-sessions/search?q=${encodeURIComponent(word)}`),
    close: () => (leave(), inSession("")),
  };
}
