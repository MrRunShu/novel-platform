import { computed, ref, watch } from "vue";
import { api } from "./api.js";
import { proposedRow } from "./chatSession.js";
import { LABELS } from "./labels.js";
import { latestOnly } from "./latest.js";
import { addNote, chat, refreshSuggestions, removeNote } from "./stores/chat.js";

// 聊天里的建议项：从库现算（GET …/suggestions），不靠聊天历史，所以刷新、重启后没处理的还在。
// 一项是 {kind, key, …}：kind 是 card（待采纳的卡）、lines（聊天里提的、挂在这张卡上等确认的新线，一条线一项）。
// 两种在同一套逻辑里，只在 KINDS 这张表上各有各的动作：card 有 accept/reject/undo，lines 有 accept/reject。
// where() 返回 {novelId, volume, scope, show}：show 为假表示这个页面不放建议项；volume 是只看哪一卷的，空串看全书
// （卡不属于任何卷时）；scope 是 card:<卡 id> 时只显示这张卡自己的。
// 卡页的聊天还多一句"这张卡里我提了 N 条…等你确认"：同样从库现算（GET …/cards/<卡>/proposals），三个数不全为 0 才有，
// 处理完（采纳、拒绝、删章）再取一次就没了；新卡没有卡 id，不取。
// 采纳、拒绝过的卡记在 chat.handled（见 stores/chat.js，键是 书:kind:key）：采纳后显示"已采纳"，拒绝后显示"已拒绝…撤销"，刷新页面后消失。
// handlers.changed()：卡、章表或卷纲变了，页面要重新取；handlers.leave()：这张卡被拒绝而藏起来了，页面该离开它。
// 动作只有 suggestionActions 一份：聊天里的建议项、聚焦页脚的按钮都调它，作用在同一份数据上。
const enc = encodeURIComponent;
const kindOf = (item) => item.kind ?? "card"; // 聚焦页脚用卡页的数据拼的项没有 kind，就是卡
const keyOf = (item) => item.key ?? item.card_id;
const handledKey = (novelId, item) => `${novelId}:${kindOf(item)}:${keyOf(item)}`;
const withKind = (item) => ({ kind: kindOf(item), key: keyOf(item), ...item });

const fetchFeed = (novelId, volume) => api("GET", `/novels/${enc(novelId)}/suggestions${volume ? `?volume=${enc(volume)}` : ""}`);

// env：{where, handlers, cardPath(卡 id), mark(item, phase), unmark(item)}
const KINDS = {
  card: {
    async accept(env, item) {
      await api("POST", `${env.cardPath(item.card_id)}/accept`);
      env.mark(item, "accepted");
      env.handlers.changed();
      env.handlers.accepted?.(item); // 可选：卡页用它在采纳后接着开写
      refreshSuggestions();
    },
    // 新建的卡被拒绝就藏起来了：正停在这张卡的页面就离开它。卡在一卷里：回整卷页，原因的说明条放在整卷页的聊天里；
    // 卡不属于任何卷：回总览，总览没有聊天栏，原因不留（留了也没处显示）。
    // 重新规划的卡被拒绝后还是这张卡（章表已还原），页面只刷新，原因放在这一页的聊天里
    async reject(env, item, reason = "") {
      await api("POST", `${env.cardPath(item.card_id)}/reject`);
      env.mark(item, "rejected");
      const { volume, scope } = env.where();
      const leaving = item.state === "new" && scope.startsWith("card:");
      const text = reason.trim();
      const noteScope = leaving ? (volume ? `volume:${volume}` : "") : scope;
      if (text && noteScope) addNote({ id: `reject:${item.card_id}`, scope: noteScope, label: LABELS.suggest.reasonLabel, text });
      if (leaving) env.handlers.leave();
      else env.handlers.changed();
      refreshSuggestions();
    },
    async undo(env, item) {
      await api("POST", `${env.cardPath(item.card_id)}/restore`);
      env.unmark(item);
      removeNote(`reject:${item.card_id}`);
      env.handlers.changed();
      refreshSuggestions();
    },
  },
  // 线是待确认对象：采纳、拒绝和线库页、控制台的"采纳 / 拒绝"是同一对接口（/pending）。采纳后线仍挂在卡上，卡页重取
  lines: {
    async accept(env, item) {
      await api("POST", `/novels/${enc(env.where().novelId)}/pending/${enc(item.key)}/accept`);
      env.mark(item, "accepted");
      env.handlers.changed();
      refreshSuggestions();
    },
    async reject(env, item) {
      await api("POST", `/novels/${enc(env.where().novelId)}/pending/${enc(item.key)}/reject`);
      env.mark(item, "rejected");
      env.handlers.changed();
      refreshSuggestions();
    },
  },
};

export function suggestionActions(where, handlers, position = () => 0) {
  const cardPath = (cardId) => `/novels/${enc(where().novelId)}/cards/${enc(cardId)}`;

  // position(item) 是处理过的卡回到列表里的位置，没有列表（页脚）就放最前
  const mark = (item, phase) => {
    const { novelId, volume } = where();
    const key = handledKey(novelId, item);
    const at = chat.handled[key]?.at ?? position(item);
    chat.handled[key] = { novelId, volume, item: withKind(item), phase, at };
  };
  const unmark = (item) => delete chat.handled[handledKey(where().novelId, item)];
  const env = { where, handlers, cardPath, mark, unmark };

  const call = (name) => (item, ...args) => KINDS[kindOf(item)][name]?.(env, item, ...args);

  return { accept: call("accept"), reject: call("reject"), undo: call("undo") };
}

export function useSuggestions(where, handlers) {
  const fetched = ref([]);
  const counts = ref(null); // 这张卡名下待确认的 {records, resources, lines}
  const begin = latestOnly();

  async function refresh() {
    const isLatest = begin();
    const { novelId, volume, scope, show } = where();
    if (!show) return void ((fetched.value = []), (counts.value = null));
    const cardId = scope.startsWith("card:") ? scope.slice(5) : "";
    try {
      const [rows, proposed] = await Promise.all([
        fetchFeed(novelId, volume),
        cardId ? api("GET", `/novels/${enc(novelId)}/cards/${enc(cardId)}/proposals`).catch(() => null) : null,
      ]);
      if (isLatest()) {
        // 库里又把它列为待处理（采纳后重新规划了）：之前"已采纳""已拒绝"的记录作废，不然新的建议卡被旧记录盖住
        for (const row of rows) delete chat.handled[handledKey(novelId, row)];
        [fetched.value, counts.value] = [rows, proposed];
      }
    } catch {
      if (isLatest()) [fetched.value, counts.value] = [[], null]; // 取不到就不画，不打扰聊天
    }
  }
  const proposed = computed(() => proposedRow(counts.value, where().novelId));

  // 这一卷（或全书）的全部（卡页也先排全，位置才对得上整卷页）
  const everything = computed(() => {
    const { novelId, volume, show } = where();
    if (!show) return [];
    const handled = Object.values(chat.handled).filter((h) => h.novelId === novelId && h.volume === volume);
    const done = new Set(handled.map((h) => handledKey(novelId, h.item)));
    const rows = fetched.value.filter((i) => !done.has(handledKey(novelId, i))).map((item) => ({ ...item, phase: "pending" }));
    // 处理过的卡回到它原来的位置，免得采纳、拒绝后一收起就跳到最后
    for (const h of [...handled].sort((a, b) => a.at - b.at)) rows.splice(Math.min(h.at, rows.length), 0, { ...h.item, phase: h.phase });
    return rows;
  });
  // 卡页只放这张卡自己的；整卷页放这一卷的建议卡，不放挂在各张卡上的线
  const list = computed(() => {
    const { scope } = where();
    const cardId = scope.startsWith("card:") ? scope.slice(5) : null;
    return everything.value.filter((i) => (cardId ? i.card_id === cardId : i.target !== "card"));
  });

  const actions = suggestionActions(where, handlers, (item) => Math.max(0, everything.value.findIndex((i) => handledKey(where().novelId, i) === handledKey(where().novelId, item))));
  return { list, proposed, refresh, ...actions };
}

// 采纳、拒绝的那一刻，这张卡在聊天里变成一条普通的历史消息（kind: "suggest"，item 是当时的快照），留在那一刻的位置，之后的新消息都在它下面；
// 待采纳的卡只画在消息流最末尾（见 ChatPanel）。撤销（拒绝后的"撤销"）让卡回到待采纳时，历史那一条标成 undone；这张卡再被采纳或拒绝时，旧的 undone 行去掉，只留最新一行。
// 历史不存后端：刷新后这些行没有了。ready 为假（对话还在还原）时不放，还原完再按 chat.handled 补；
// 用 sync 是为了这一行在采纳那一刻就进消息流，排在紧接着到来的消息前面。
export function useSuggestionHistory(list, ready, messages, add) {
  const idOf = (item) => `${kindOf(item)}:${keyOf(item)}`;
  watch(
    [ready, list],
    () => {
      if (!ready.value) return;
      for (const item of list.value) {
        const sid = idOf(item);
        const row = messages.value.find((m) => m.kind === "suggest" && m.sid === sid && !m.undone);
        if (item.phase === "pending") {
          if (row) row.undone = true;
        } else if (!row) {
          // 同一张卡先被拒绝（后来撤销、重新规划）再被采纳，聊天里只留最新一行：把这张卡之前"已撤销"的历史行去掉，免得两行标题一样看不出哪张是现在的
          for (let i = messages.value.length - 1; i >= 0; i--) {
            const m = messages.value[i];
            if (m.kind === "suggest" && m.sid === sid && m.undone) messages.value.splice(i, 1);
          }
          add({ kind: "suggest", sid, item: { ...item }, undone: false });
        }
      }
    },
    { flush: "sync" },
  );
}
