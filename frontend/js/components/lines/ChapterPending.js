import { onMounted, ref, watch } from "vue";
import PendingItems from "./PendingItems.js";
import { api } from "../../api.js";
import { LINES } from "../../labels.js";
import { latestOnly } from "../../latest.js";
import { useBusyAction } from "../../busyAction.js";
import { chat, refreshSuggestions } from "../../stores/chat.js";

// 章页正文下方的"待确认"条：这一章写完后 AI 提的线记录、新线候选、资源变化，就地采纳 / 拒绝；没有待确认的就什么都不画。
// url 是这一章的 …/proposals 接口。采纳 / 拒绝后重取自己，并发出 changed（章页的线标记跟着重取）；
// 聊天里、线库里处理了同一批东西时 chat.suggestTick 会变，也重取。取不到就不画，不打扰读章。
// 写完后更新失败时（updateError 非空，后端存在章上）在这里显示原因和"重试"，不自动重试：点了就 POST retryUrl，
// 成功后发出 changed（页面重取章，错误就没了），并 refreshSuggestions 让聊天里"我提了 N 条"那一句的条数和这一条一起更新。
export default {
  components: { PendingItems },
  props: {
    novelId: { type: String, required: true },
    url: { type: String, required: true },
    offEnd: Boolean, // 这一章没有停在计划的章末：它提的新线候选旁提醒"可能来自越界内容"
    updateError: { type: String, default: "" }, // 写完后更新失败的原因；空串是没失败
    retryUrl: { type: String, default: "" },
  },
  emits: ["changed"],
  setup(props, { emit }) {
    const items = ref([]);
    const begin = latestOnly();
    async function load() {
      const isLatest = begin();
      try {
        const got = await api("GET", props.url);
        if (isLatest()) items.value = got;
      } catch {
        if (isLatest()) items.value = [];
      }
    }
    onMounted(load);
    watch(() => [props.url, chat.suggestTick], load);
    const done = async () => {
      await load();
      emit("changed");
    };
    const { busy, error, run } = useBusyAction();
    const retry = () =>
      run(async () => {
        await api("POST", props.retryUrl);
        emit("changed");
        refreshSuggestions();
      });
    return { items, done, retry, busy, error, L: LINES.chapterPending };
  },
  template: `
    <section v-if="items.length || updateError" class="cpend" :aria-label="L.title">
      <div class="cpend__head"><span class="cpend__title">{{ L.title }}</span><span v-if="items.length" class="cpend__hint">{{ L.hint }}</span></div>
      <div v-if="updateError" class="cpend__fail" role="status">
        <span class="cpend__fail-text">{{ L.failed }}{{ updateError }}</span>
        <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="retry">{{ busy ? L.retrying : L.retry }}</button>
      </div>
      <p v-if="error" class="cpend__fail-error" role="alert">{{ error }}</p>
      <PendingItems v-if="items.length" :novel-id="novelId" :items="items" :kinds="L.kinds" :off-end="offEnd" @done="done" />
    </section>`,
};
