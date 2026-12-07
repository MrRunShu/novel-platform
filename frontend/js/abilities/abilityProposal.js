import { computed, ref, watch } from "vue";
import { api } from "../api.js";
import { changeRow } from "../chatSession.js";
import { ABILITIES } from "../labels.js";
import { latestOnly } from "../latest.js";
import { addNote, chat, postToChat, refreshSuggestions } from "../stores/chat.js";

// AI 提的、等作者确认的能力与规则修改：从库现算（GET …/abilities/proposal），不靠聊天历史，所以刷新后还在。
// 聊天里的"✦ AI 建议"卡和能力与规则页顶部是同一份，各自用这个函数，采纳、拒绝后靠 chat.suggestTick 一起重取。
// enabled() 为假（不是世界观的对话）就不取。handlers.changed()：设定正文或结构变了，页面要重新取。
// 采纳后在世界观的聊天里放"已改"行（结构一条、概述一条，各自可撤销）；页面顶部那对按钮（PendingActions）和聊天卡都走 settle。
const enc = encodeURIComponent;

export function useAbilityProposal(novelId, enabled, handlers) {
  const L = ABILITIES.proposal;
  const proposal = ref(null);
  const begin = latestOnly();
  const base = () => `/novels/${enc(novelId())}/abilities`;

  async function refresh() {
    const isLatest = begin();
    if (!enabled()) return void (proposal.value = null);
    try {
      const got = await api("GET", `${base()}/proposal`);
      if (isLatest()) proposal.value = got;
    } catch {
      if (isLatest()) proposal.value = null; // 取不到就不画，不打扰
    }
  }
  watch(() => [novelId(), enabled(), chat.suggestTick], refresh, { immediate: true });

  function settle({ verb, result }) {
    if (verb === "accept") {
      const { structure, overview } = result;
      if (structure) postToChat(novelId(), "world", changeRow("已改", L.changed, structure.change_id, `${base()}/undo/${enc(structure.change_id)}`));
      if (overview) postToChat(novelId(), "world", changeRow("已改", L.introChanged, overview.change_id));
    }
    handlers.changed();
    refreshSuggestions();
  }

  // 聊天里的建议卡用 SuggestionCard 的壳：item 是它认的形状，采纳、拒绝由这里接上
  const item = computed(() => proposal.value && { kind: "abilities", created: proposal.value.created, card_id: "abilities", name: L.name, one_line: proposal.value.summary, points: proposal.value.points, state: "new", phase: "pending" });
  async function accept() {
    settle({ verb: "accept", result: await api("POST", `${base()}/proposal/accept`) });
  }
  async function reject(_item, reason = "") {
    await api("POST", `${base()}/proposal/reject`);
    if (reason.trim()) addNote({ id: "reject:abilities", scope: "world", label: L.rejectLabel, text: reason.trim() });
    settle({ verb: "reject" });
  }
  return { proposal, item, refresh, accept, reject, undo: async () => {}, settle };
}
