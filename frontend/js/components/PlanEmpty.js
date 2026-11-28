import { nextTick, onBeforeUnmount, ref } from "vue";
import { api, errorText } from "../api.js";
import { PLAN_AI } from "../labels.js";
import { watchPlanRetry } from "../planProgress.js";
import { refreshSuggestions } from "../stores/chat.js";
import ErrorNotice from "./ErrorNotice.js";
import Icon from "./Icon.js";

// "让 AI 规划章节"：卡一个章都没有时是首次规划，已有章（都还没写）时是重新规划（replan），卡页和聚焦页共用。
// 一格可选的"你的意见"，原话随请求发给后端；规划的结果是建议卡，采纳或拒绝走现有的建议卡。
// base 是这张卡的接口路径；规划成功 emit("done")，由上层重新取章。进行中按钮禁用，失败显示后端的话。
const OPINION_MAX = 2000; // 和后端 plan.IDEA_MAX 同一个上限

export default {
  components: { ErrorNotice, Icon },
  props: {
    base: { type: String, required: true },
    canPlan: { type: Boolean, default: true },
    replan: { type: Boolean, default: false },
  },
  emits: ["done"],
  setup(props, { emit }) {
    const busy = ref(false);
    const error = ref("");
    const opinion = ref("");
    const input = ref(null);
    const open = ref(!props.replan); // 重新规划平时收成一行，免得占章列表的地方
    const retry = ref(0); // 规划被校验打回、正在重问第几次
    let stopWatch = null;
    const stop = () => {
      stopWatch?.();
      stopWatch = null;
      retry.value = 0;
    };
    onBeforeUnmount(stop);
    async function plan() {
      busy.value = true;
      error.value = "";
      stopWatch = watchPlanRetry(props.base, (n) => (retry.value = n));
      try {
        await api("POST", `${props.base}/plan/generate`, { opinion: opinion.value.trim() });
        opinion.value = "";
        open.value = !props.replan;
        emit("done");
        refreshSuggestions(); // 聊天里的建议卡跟着出现
      } catch (e) {
        error.value = errorText(e);
      } finally {
        stop();
        busy.value = false;
      }
    }
    // 控制台的"设定已变"带人来这里：滚到可见并把光标放进意见框
    async function focus() {
      open.value = true;
      await nextTick();
      input.value?.scrollIntoView({ block: "center", behavior: "smooth" });
      input.value?.focus({ preventScroll: true });
    }
    return { PLAN_AI, OPINION_MAX, busy, retry, error, opinion, open, input, plan, focus };
  },
  template: `
    <div v-if="!open" class="plan-fold"><button type="button" class="soft-btn" :disabled="!canPlan" @click="focus">{{ PLAN_AI.replanOpen }}</button></div>
    <div v-else class="plan-empty" :class="{ 'plan-empty--replan': replan }">
      <p class="plan-empty__text">{{ replan ? PLAN_AI.replanText : PLAN_AI.emptyText + (canPlan ? PLAN_AI.emptyHint : '') }}</p>
      <div v-if="canPlan" class="plan-empty__row">
        <label class="plan-empty__opinion">
          <span v-if="!replan" class="plan-empty__label">{{ PLAN_AI.opinion }}</span>
          <textarea ref="input" v-model="opinion" class="plan-empty__input" :rows="replan ? 1 : 2" :maxlength="OPINION_MAX" :placeholder="PLAN_AI.opinionHolder" :aria-label="PLAN_AI.opinion" :disabled="busy"></textarea>
        </label>
        <button type="button" class="honey" :disabled="busy" @click="plan"><Icon name="sparkle" :size="18" />{{ busy ? (retry ? PLAN_AI.busyRetry(retry) : PLAN_AI.busy) : replan ? PLAN_AI.replan : PLAN_AI.plan }}</button>
      </div>
      <ErrorNotice v-if="error" :text="error" :on-discard="() => (error = '')" />
    </div>`,
};
