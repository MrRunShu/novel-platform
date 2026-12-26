import { computed, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { stepNumber } from "../route/layout.js";
import { FormActs, Glyph, Segmented, useForm } from "../ui/index.js";
import { REPUSH } from "./labels.js";
import { redoPlan } from "./model.js";

// 调整走向的表单，放在剧情路线图右侧面板的位置：① 新的选择 ② 原因 ③ 后续剧情（接回原剧情／重新推演后续）。
// 接回哪一步记在外面（rejoinId，图上也能点带黄圈的圆点改它），这里用 ‹ › 挑。
// 填好交给 save(动作) => Promise：存上了由外面收起这张表单。
export default {
  components: { FormActs, Glyph, Segmented },
  props: {
    steps: { type: Array, required: true }, // 整张卡的步，按先后
    stepId: { type: String, required: true }, // 改哪一步的选择
    startChoice: { type: String, default: "" }, // 点的是哪条没选的选项；自己加的就是空
    rejoinId: { type: String, default: "" }, // 接回哪一步；空 = 后面全部重推
    perform: { type: Function, required: true },
    save: { type: Function, required: true },
  },
  emits: ["update:rejoinId", "cancel"],
  setup(props, { emit }) {
    const { draft, form, save, cancel } = useForm(() => `step:${props.stepId}/repush`, () => ({ choice: props.startChoice, reason: "" }), emit);
    if (props.startChoice) form.value.choice = props.startChoice; // 上次写到一半，这次点了另一条选项：换成这一条，原因留着
    const index = computed(() => props.steps.findIndex((s) => s.id === props.stepId));
    const step = computed(() => props.steps[index.value]);
    const plan = computed(() => redoPlan(props.steps, props.stepId, props.rejoinId));
    const mode = computed(() => (props.rejoinId ? "rejoin" : "all"));
    const modes = computed(() => [
      { value: "rejoin", label: REPUSH.rejoin, disabled: !plan.value.candidates.length },
      { value: "all", label: REPUSH.redoAll },
    ]);
    const at = computed(() => plan.value.candidates.indexOf(props.rejoinId));
    const rejoinText = computed(() => {
      const i = props.steps.findIndex((s) => s.id === props.rejoinId);
      return i < 0 ? "" : REPUSH.rejoinAt(stepNumber(props.steps, i), props.steps[i].event);
    });
    const setMode = (m) => emit("update:rejoinId", m === "rejoin" ? plan.value.candidates[0] : "");
    const move = (d) => emit("update:rejoinId", plan.value.candidates[at.value + d]);
    const missing = computed(() => COMMON.missing(!form.value.choice.trim() && REPUSH.choiceName, !form.value.reason.trim() && REPUSH.reasonName));
    const note = computed(() => (plan.value.redoCount ? REPUSH.note(plan.value.redoCount, plan.value.writtenCount) : REPUSH.noteNone));
    // 接回去会拿掉哪几步、连累后面哪几步，后端算；读不到就不说，不挡着他改
    const cost = ref({ dropped: [], affected: [] });
    let turn = 0;
    watch(() => [props.stepId, props.rejoinId], async () => {
      const mine = ++turn;
      const found = await props.perform({ type: "preview-repush", stepId: props.stepId, rejoinStepId: props.rejoinId || null }).catch(() => null);
      if (mine === turn) cost.value = found || { dropped: [], affected: [] };
    }, { immediate: true });
    const submit = () => save(({ choice, reason }) => props.save({ type: "repush", stepId: props.stepId, choice: choice.trim(), reason: reason.trim(), rejoinStepId: props.rejoinId || null }));
    return { draft, form, cancel, step, plan, mode, modes, at, rejoinText, setMode, move, missing, note, cost, submit, COMMON, REPUSH, number: computed(() => stepNumber(props.steps, index.value)) };
  },
  template: `
    <aside class="rt-panel cp-form" :aria-label="REPUSH.title(number)" data-scroll="list">
      <div class="rt-panel__head"><span class="rt-panel__no">{{ REPUSH.title(number) }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s rt-panel__close" :aria-label="COMMON.close" @click="cancel"><Glyph name="close" :size="12" /></button></div>
      <div v-if="step.choice" class="rt-note">{{ REPUSH.was }}<s class="cp-form__was">{{ step.choice }}</s></div>
      <label class="rt-field"><span class="rt-field__label"><span>{{ REPUSH.choice }}</span><em class="cp-form__req">{{ COMMON.required }}</em></span>
        <textarea v-model="form.choice" :disabled="draft.busy" class="ui-in" rows="2" :placeholder="REPUSH.choiceHint"></textarea></label>
      <label class="rt-field"><span class="rt-field__label"><span>{{ REPUSH.reason }}</span><em class="cp-form__req">{{ COMMON.required }}</em><span>{{ REPUSH.reasonNote }}</span></span>
        <textarea v-model="form.reason" :disabled="draft.busy" class="ui-in" rows="2" :placeholder="REPUSH.reasonHint"></textarea></label>
      <div class="rt-field"><span class="rt-field__label"><span>{{ REPUSH.after }}</span></span>
        <Segmented class="cp-form__seg" :model-value="mode" :options="modes" :label="REPUSH.after" small @update:model-value="setMode" />
        <template v-if="mode === 'rejoin'">
          <div class="cp-form__rejoin">
            <button type="button" class="ui-arr" :disabled="at <= 0" :aria-label="REPUSH.earlier" :title="REPUSH.earlier" @click="move(-1)">‹</button>
            <span class="cp-form__at ui-one" :title="rejoinText">{{ rejoinText }}</span>
            <button type="button" class="ui-arr" :disabled="at >= plan.candidates.length - 1" :aria-label="REPUSH.later" :title="REPUSH.later" @click="move(1)">›</button>
          </div>
          <div v-if="cost.dropped.length" class="rt-notice" role="status"><b>{{ REPUSH.dropped }}</b><span v-for="x in cost.dropped" :key="x.id">{{ COMMON.step(x.n) }}{{ x.name && '　' + x.name }}</span></div>
          <span v-else class="rt-note">{{ REPUSH.onMap }}</span>
        </template>
        <span v-else-if="!plan.candidates.length" class="rt-note">{{ REPUSH.cannotRejoin }}</span>
      </div>
      <div v-if="!cost.dropped.length || plan.writtenCount" class="rt-note">{{ note }}</div>
      <div v-if="cost.affected.length" class="rt-notice" role="status"><b>{{ REPUSH.affected }}</b><span v-for="x in cost.affected" :key="x">{{ x }}</span></div>
      <FormActs small look="ai" :submit="REPUSH.submit" :busy-text="COMMON.busy" :busy="draft.busy" :error="draft.error" :need="missing" @submit="submit" @cancel="cancel" />
    </aside>`,
};
