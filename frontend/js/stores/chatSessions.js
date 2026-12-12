import { reactive } from "vue";
import { api, setChatSessionSource } from "../api.js";

// 这本书的聊天对话列表和当前是哪一个：对话属于书，不属于某个页面，所以换页面时当前对话不变。
// 当前对话的 id 记在 localStorage（读写失败不影响使用）；列表以后端为准，改动后各函数自己更新本地那份。
// 没有对话时 currentId 是空串：作者发第一句话时才建（见 ChatPanel）。作者点"新对话"建出的空对话，同一种最多留一个。
export const chatSessions = reactive({ novelId: "", list: [], loaded: false, currentId: "" });
// 只给这本书自己的请求带：在书架上删别的书时，手里的对话不是那本书的
setChatSessionSource((path) => {
  const own = `/novels/${encodeURIComponent(chatSessions.novelId)}`;
  return path === own || path.startsWith(`${own}/`) ? chatSessions.currentId : "";
});

const base = (novelId) => `/novels/${encodeURIComponent(novelId)}/chat-sessions`;
const storeKey = (novelId) => `novel-platform.chat-session.${novelId}`;
const remember = (novelId, id) => {
  try {
    id ? localStorage.setItem(storeKey(novelId), id) : localStorage.removeItem(storeKey(novelId));
  } catch {
    // 存不了只是下次打开不记得上次用的是哪个
  }
};
const recalled = (novelId) => {
  try {
    return localStorage.getItem(storeKey(novelId)) ?? "";
  } catch {
    return "";
  }
};

export const sessionOf = (id) => chatSessions.list.find((s) => s.id === id) ?? null;

function select(id) {
  chatSessions.currentId = id;
  remember(chatSessions.novelId, id);
}

// 没有指定时落在最近用过的普通对话上，没有就空着：不能自己跳进推演，作者打的字会发进去
const latestPlain = () => chatSessions.list.find((s) => !s.deduce)?.id ?? "";
// 还没说过话、也没起名：建的时候两个时间相同，说一句话后端就更新 last_used
const isBlank = (s) => !s.title && s.created === s.last_used;
// 发话那一刻就记成用过了，不等列表取回来
export const markUsed = (id) => {
  const s = sessionOf(id);
  if (s) s.last_used = new Date().toISOString();
};

// 取这本书的列表。换了书就重选当前对话：记着的那个还在就用它，否则见 latestPlain
export async function loadSessions(novelId) {
  const list = await api("GET", base(novelId));
  if (chatSessions.novelId !== novelId) {
    chatSessions.novelId = novelId;
    chatSessions.currentId = "";
  }
  chatSessions.list = list;
  chatSessions.loaded = true;
  const keep = [chatSessions.currentId, recalled(novelId)].find((id) => id && list.some((s) => s.id === id));
  select(keep ?? latestPlain());
}

// 新建并成为当前对话（已经有一个同种的空对话就切过去）；startedOn 是此刻的页面范围（world / volume:<卷id> / card:<卡id>）
export async function createSession(novelId, { deduce, startedOn }) {
  const blank = chatSessions.list.find((s) => s.deduce === deduce && isBlank(s));
  if (blank) {
    select(blank.id);
    return blank;
  }
  const made = await api("POST", base(novelId), { deduce, started_on: startedOn });
  chatSessions.list = [made, ...chatSessions.list];
  select(made.id);
  return made;
}

export const selectSession = select;

// 分叉出来的对话进列表并成为当前对话
export function adoptSession(made) {
  chatSessions.list = [made, ...chatSessions.list];
  select(made.id);
}

export const searchSessions = (novelId, q) => api("GET", `${base(novelId)}/search?q=${encodeURIComponent(q)}`);

export async function renameSession(novelId, id, title) {
  const renamed = await api("PUT", `${base(novelId)}/${encodeURIComponent(id)}`, { title });
  chatSessions.list = chatSessions.list.map((s) => (s.id === id ? renamed : s));
}

export async function removeSession(novelId, id) {
  await api("DELETE", `${base(novelId)}/${encodeURIComponent(id)}`);
  chatSessions.list = chatSessions.list.filter((s) => s.id !== id);
  if (chatSessions.currentId === id) select(latestPlain());
}
