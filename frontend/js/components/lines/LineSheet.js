import { ref, watch } from "vue";
import { api, errorText } from "../../api.js";
import { LABELS, LINES } from "../../labels.js";
import ErrorNotice from "../ErrorNotice.js";
import LineDetail from "./LineDetail.js";

// 卷页中间那张卡里的线页面：卷页主线流程停在审稿时，点建议卡上的"看这条线"，中间卡从卷纲换成 AI 这次构思的主线（只看不改），聊天不动。
// 外框和线库页展开一条线一样（.lines），里面就是线库的 LineDetail（readonly），这次的草稿节点由它画成淡金色。
// preview 是流程审稿暂停里的那份（{name, role, new, serial, volume, nodes}）：书里已有主线时取库里的主线（已写的记录、已确认的计划节点照画）；
// 第一次定主线（new）时线还不在库里，按草稿拼一个空的线对象，不发请求。
// 顶上一条："AI 构思的主线 · 等你采纳"、"采纳"（emit accept；聊天正在回复时禁用）、"返回卷纲"（emit back）。稿没了（采纳、跳过、重新起草）由卷页切回卷纲。
// tick 变了就重取：卷页聊天里改过节拍、点过撤销，已确认的计划节点跟着变。
export default {
  components: { ErrorNotice, LineDetail },
  props: {
    novelId: { type: String, required: true },
    preview: { type: Object, required: true },
    busy: Boolean, // 聊天正在回复：采纳先禁用（和聊天里建议卡一样，回复在跑时不给采纳）
    tick: { type: Number, default: 0 }, // 卷页聊天改过节拍、撤销过就加一，这里重取
  },
  emits: ["accept", "back"],
  setup(props) {
    const line = ref(null);
    const lines = ref([]);
    const people = ref([]);
    const error = ref("");
    const base = () => `/novels/${encodeURIComponent(props.novelId)}`;

    function draftLine() {
      const { name, role, serial } = props.preview;
      return {
        id: "", name, role, serial, state: "", is_main: true, is_long: false, is_reference: false, open: true,
        records: [], planned: [], opens: [], opened_by: null, main_impact: "", planned_clash: "", people_note: "",
      };
    }
    async function load() {
      error.value = "";
      if (props.preview.new) return (line.value = draftLine());
      try {
        const all = await api("GET", `${base()}/lines`);
        const main = all.find((l) => l.is_main && l.state === "");
        if (!main) throw new Error(LINES.sheetNoMain);
        line.value = await api("GET", `${base()}/lines/${encodeURIComponent(main.id)}`);
        lines.value = all;
        people.value = main.people ?? [];
      } catch (e) {
        error.value = errorText(e);
      }
    }
    watch(() => props.tick, load, { immediate: true });
    return { line, lines, people, error, LINES, accept: LABELS.suggest.accept };
  },
  template: `
    <div class="lines">
      <div class="ldraft">
        <span class="ldraft__title">{{ LINES.sheetTitle }}</span>
        <button type="button" class="soft-btn soft-btn--deep" :disabled="busy" @click="$emit('accept')">{{ accept }}</button>
        <button type="button" class="soft-btn" @click="$emit('back')">{{ LINES.sheetBack }}</button>
      </div>
      <ErrorNotice v-if="error" :text="error" />
      <LineDetail v-else-if="line" :novel-id="novelId" :line="line" :lines="lines" :people="people" :draft="preview" readonly />
      <p v-else class="page__hint" role="status">{{ LINES.loading }}</p>
    </div>`,
};
