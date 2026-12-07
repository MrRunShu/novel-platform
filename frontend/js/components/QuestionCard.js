import { computed, reactive, ref } from "vue";
import { api, errorText } from "../api.js";
import { LABELS } from "../labels.js";
import { generatePlan } from "../planProgress.js";

// 聊天里的"问题卡"：这张卡上 AI 规划时必须知道、又没法自己补的问题（卡的 questions，每项 {q, a}，a 为空串是还没回答）。
// 样子和三个固定问题的卡（ChatCard.js 的 .qcard）一致：一次一题，题头、题目、输入框、"上一题／跳过"、按钮。
// 和卡纲控制台的"待回答"页签是同一份数据：这里不存回答，已存的回答都从 questions 读，保存后 emit("saved")，页面重取卡，两处一起更新。
// 输入框里还没点"保存"的字只放在 drafts（内存），刷新就丢；保存失败时 drafts 原样留着，错误显示在卡里。
// 两个动作：保存（只存回答）、按回答重新规划（先存，再走和卡页"重新规划"同一个 generatePlan，意见为空，结果是聊天里的建议卡）。
const L = LABELS.qcard;

export default {
  props: {
    questions: { type: Array, required: true },
    consoleUrl: { type: String, required: true }, // PUT 回答的接口（和控制台同一个）
    planBase: { type: String, required: true }, // 这张卡的接口路径，规划用
  },
  emits: ["saved"],
  setup(props, { emit }) {
    const drafts = reactive({}); // {问题原文: 输入框里的字}，只记作者动过的。按原文记：换了一批问题，旧字不能串到新问题下
    const busy = ref(false);
    const retry = ref(0);
    const error = ref("");
    const step = ref(0);
    const rows = computed(() =>
      props.questions.map((item, index) => {
        const text = drafts[item.q] ?? item.a;
        return { index, q: item.q, text, answered: !!item.a, dirty: text.trim() !== item.a && text.trim() !== "" };
      }),
    );
    const dirty = computed(() => rows.value.filter((r) => r.dirty));
    const at = computed(() => Math.min(step.value, rows.value.length - 1)); // 问题变少时别停在不存在的那题
    const cur = computed(() => rows.value[at.value]);
    const isLast = computed(() => at.value === rows.value.length - 1);
    const go = (d) => (step.value = at.value + d);
    // 作者把已存的回答清空：不当成"回答"保存（和控制台一样不收空回答），框里的字留着由作者自己决定
    async function save() {
      const saving = dirty.value;
      const answers = saving.map((r) => ({ index: r.index, answer: r.text.trim() }));
      if (!answers.length) return true;
      error.value = "";
      try {
        await api("PUT", props.consoleUrl, { answers });
        saving.forEach((r) => delete drafts[r.q]);
        emit("saved");
        return true;
      } catch (e) {
        error.value = errorText(e);
        return false;
      }
    }
    async function run(action) {
      busy.value = true;
      try {
        await action();
      } finally {
        busy.value = false;
      }
    }
    const onSave = () => run(save);
    const onReplan = () =>
      run(async () => {
        if (!(await save())) return;
        try {
          await generatePlan(props.planBase, "", (n) => (retry.value = n));
          emit("saved");
        } catch (e) {
          error.value = errorText(e);
        }
      });
    return { L, rows, dirty, busy, retry, error, drafts, at, cur, isLast, go, onSave, onReplan };
  },
  template: `
    <section class="qcard" :aria-label="L.title">
      <div class="qcard__meta">
        <span>{{ L.title }}</span>
        <span v-if="rows.length > 1">{{ L.no(at + 1, rows.length) }}</span>
      </div>
      <span class="qcard__title">{{ cur.q }}<span v-if="cur.dirty" class="pill-tag qcard__tag">{{ L.unsaved }}</span><span v-else-if="cur.answered" class="pill-tag pill-tag--mine qcard__tag">{{ L.answered }}</span></span>
      <div class="qcard__opts">
        <div class="qopt qopt--fill" :class="{ 'qopt--on': !!cur.text.trim() }">
          <span class="qopt__dot"></span>
          <textarea :key="cur.q" rows="3" class="qopt__input qopt__input--multi" :value="cur.text" :disabled="busy" :aria-label="L.aria(cur.q)" :placeholder="L.holder" @input="drafts[cur.q] = $event.target.value"></textarea>
        </div>
      </div>
      <div class="qcard__foot">
        <span class="qcard__side">
          <button v-if="rows.length > 1" type="button" class="qcard__plain" :disabled="at === 0" @click="go(-1)">{{ L.prev }}</button>
          <button v-if="!isLast" type="button" class="qcard__plain" @click="go(1)">{{ L.skip }}</button>
        </span>
        <button v-if="!isLast" type="button" class="soft-btn soft-btn--deep" @click="go(1)">{{ L.next }}</button>
        <span v-else class="qcard__actions">
          <button type="button" class="soft-btn" :disabled="busy || !dirty.length" @click="onSave">{{ L.save }}</button>
          <button type="button" class="soft-btn soft-btn--deep" :disabled="busy" @click="onReplan">{{ busy && retry ? L.busyRetry(retry) : busy ? L.busy : L.replan }}</button>
        </span>
      </div>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </section>`,
};
