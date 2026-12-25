import { nextTick, reactive } from "vue";

// 聊天面板和各页面共用的状态。book 是地址里现在这本书；quote 和 notes 记着自己属于哪本书，换到别的书就看不到、也发不出去。
// quote 是用户点了"引用"的那段内容：{novelId, ref, text}，聊天输入框用 quoteNow 读它。showTick 加一是页面请聊天栏露出来。
// outbox 是页面想放进某个对话的消息（写完一章的概述和确认卡）：对话面板可能没打开、或正在换对话，
// 所以先放这里，由对应对话加载完后自己取走。
// notes 是随下一条消息一起发给 AI 的补充说明条 [{id, novelId, scope, label, text}]（比如拒绝建议卡时说的原因），发出去就清掉，服务端不存。
// ideas 是卷纲页存下、还没发给 AI 的想法 {对话: 文字}（见 ideaDraft.js）。
// handled 是这次页面会话里作者处理过的建议卡 {novelId:kind:key: {novelId, volume, item, phase: accepted|rejected}}（目前只有 kind=card 会进来）：刷新后消失，
// 放这里是因为拒绝新建的卡会换页，"已拒绝…撤销"那一行要在整卷页的聊天里接着显示。
// asks 是页面想以作者的名义对 AI 说的话 [{novelId, scope, text, notes, onRejected}]：对应对话的面板空下来（加载完、不忙）后替作者发出去；onRejected(原因) 在服务器开流前就拒绝时调用，让页面把字和草稿放回去。
// fill 是退回、分叉之后放回输入框的那一句 {novelId, text, quote}，quote 是它原来带的引用；只在内存里，不自动发。rewound 是退回后没退掉的清单 {novelId, kept}，等聊天面板显示。
// jump 是搜索点中的那一句 {sessionId, uuid}，对话还原完后滚过去。pageTick 加一就把当前页面整个重画（退回改了书里的内容）。
// suggestTick 加一，所有聊天面板就重取建议卡（页面上别处采纳、拒绝了时用）。
export const chat = reactive({
  book: "",
  showTick: 0,
  quote: null,
  outbox: [],
  notes: [],
  ideas: {},
  handled: {},
  asks: [],
  fill: null,
  rewound: null,
  jump: null,
  pageTick: 0,
  suggestTick: 0,
});

export const refreshSuggestions = () => chat.suggestTick++;
// 那一句放回输入框（退回、分叉之后）
export const refillComposer = (text, quote = null) => {
  chat.fill = { novelId: chat.book, text, quote };
};
// 书里的内容被退回了：当前页面整个重画（各页、各组件都重取）
export async function redrawPage() {
  chat.handled = {}; // "已拒绝…撤销"这类行说的是退回前的事
  chat.pageTick++;
  await nextTick();
}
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
