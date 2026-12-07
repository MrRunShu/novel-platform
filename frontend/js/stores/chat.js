import { reactive } from "vue";
import { api, errorText } from "../api.js";

// 聊天面板和各页面共用的状态。book 是地址里现在这本书；quote 和 notes 记着自己属于哪本书，换到别的书就看不到、也发不出去。
// quote 是用户点了"引用"的那段内容：{novelId, ref, text}，聊天输入框用 quoteNow 读它。showTick 加一是页面请聊天栏露出来。
// model 是全局的模型选择（不属于某个对话）：多个页面的输入区共用一份，只请求一次。
// outbox 是页面想放进某个对话的消息（写完一章的概述和确认卡）：对话面板可能没打开、或正在换对话，
// 所以先放这里，由对应对话加载完后自己取走。
// notes 是随下一条消息一起发给 AI 的补充说明条 [{id, novelId, scope, label, text}]（比如拒绝建议卡时说的原因），发出去就清掉，服务端不存。
// 聚焦页上"发送给 AI"的批注也是一条说明条，多带 kind: "annotation" 和 target（见 annotations.js）；"交给 AI"时按 target 让 AI 去改。
// drafts 是"保存"的批注草稿 {批注 id: 文字}，draftMeta 记着每份草稿是哪一处的 {批注 id: {label, target, scope}}（草稿要变成批注条时用，见 annotations.js 的 promoteDrafts），annoOpen 是现在开着批注框的那一处（同时只开一个）：都只在内存里，刷新就丢。
// handled 是这次页面会话里作者处理过的建议卡 {novelId:kind:key: {novelId, volume, item, phase: accepted|rejected}}（目前只有 kind=card 会进来）：刷新后消失，
// 放这里是因为拒绝新建的卡会换页，"已拒绝…撤销"那一行要在整卷页的聊天里接着显示。
// asks 是页面想以作者的名义对 AI 说的话 [{novelId, scope, text, notes, onRejected}]：对应对话的面板空下来（加载完、不忙）后替作者发出去；onRejected(原因) 在服务器开流前就拒绝时调用，让页面把字和草稿放回去。
// stationRequest 是"请开始补某一站" {novelId, step}（AI 或确认卡提的）：世界观页的聊天空下来后取走。
// suggestTick 加一，所有聊天面板就重取建议卡（页面上别处规划了章表时用）。
// applyTick 加一并记下 applyScope，对应对话的面板就替作者点一下"交给 AI"（聚焦页批注"发送给 AI"时用，见 requestApply）。
export const chat = reactive({
  book: "",
  showTick: 0,
  quote: null,
  outbox: [],
  notes: [],
  drafts: {},
  draftMeta: {},
  annoOpen: "",
  handled: {},
  asks: [],
  stationRequest: null,
  suggestTick: 0,
  applyTick: 0,
  applyScope: "",
  model: { current: null, options: [], loaded: false, error: "" },
});

export const refreshSuggestions = () => chat.suggestTick++;
export const requestStation = (novelId, step = "") => {
  chat.stationRequest = { novelId, step };
};
export const requestApply = (scope) => {
  chat.applyScope = scope;
  chat.applyTick++;
  chat.showTick++;
};
export const trackBook = (router) => router.afterEach((to) => (chat.book = to.params.id ?? ""));
const inBook = (item) => item.novelId === chat.book;
export const notesOf = (scope) => chat.notes.filter((n) => inBook(n) && n.scope === scope);
export const addNote = (note) => {
  const made = { novelId: chat.book, ...note }; // 放回去的说明条保留原来的书
  chat.notes = [...chat.notes.filter((n) => n.id !== made.id || n.novelId !== made.novelId), made];
};
export const removeNote = (id) => {
  chat.notes = chat.notes.filter((n) => n.id !== id);
};
// sending：这批说明条已经发给 AI、在等结果。聊天里已有那条"用户"消息，输入框上方就不再显示它们；成功后 removeNote，失败时 on=false 让标签回来
export const markSending = (ids, on) => {
  chat.notes = chat.notes.map((n) => {
    if (!ids.includes(n.id)) return n;
    const { sending, ...rest } = n;
    return on ? { ...rest, sending: true } : rest;
  });
};

export const askChat = (novelId, scope, text, notes = [], onRejected = null) => {
  chat.asks.push({ novelId, scope, text, notes, onRejected });
  chat.showTick++;
};
export const postToChat = (novelId, scope, message) => chat.outbox.push({ novelId, scope, message });

const QUOTE_MAX = 8000; // 引用会随消息发给后端：整页的长文不能原样塞进去

export const setQuote = (quote) => {
  if (!quote) return void (chat.quote = null);
  const text = quote.text.length > QUOTE_MAX ? quote.text.slice(0, QUOTE_MAX - 1) + "…" : quote.text;
  chat.quote = { novelId: chat.book, ...quote, text };
  chat.showTick++;
};
export const quoteNow = () => (chat.quote && inBook(chat.quote) ? chat.quote : null);

function applyModel({ current, options }) {
  Object.assign(chat.model, { current, options, error: "" });
}

// 失败后 inflight 要清掉：否则永远拿着那次失败的结果，重试不会再发请求
let inflight = null;
export function loadModel() {
  inflight ??= api("GET", "/model")
    .then(applyModel)
    .catch((e) => {
      inflight = null;
      chat.model.error = errorText(e);
    })
    .finally(() => {
      chat.model.loaded = true;
    });
  return inflight;
}

// 选同一家就不用请求；型号用这家的默认型号。失败时把原因放进 chat.model.error，模型菜单里显示
export async function chooseModel(option) {
  if (chat.model.current?.provider === option.id) return true;
  try {
    applyModel(await api("PUT", "/model", { provider: option.id, model: option.default_model }));
    return true;
  } catch (e) {
    chat.model.error = errorText(e);
    return false;
  }
}
