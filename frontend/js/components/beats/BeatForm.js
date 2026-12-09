import { onMounted, ref } from "vue";
import { errorText } from "../../api.js";
import { BEATS } from "../../labels.js";

// "＋ 写一个节拍"的小表单：作者手写一个已确认的节拍。字段：谁、地点、目标（必填）、冲突、结果和价值的变化、主角变化、理由、备注（这三栏可不写）、埋下什么、
// 挂哪条线（可以不挂，挂了要选种类）、回收哪笔伏笔（可以不收）。样式沿用只要名字的小表单（NameForm 的 .name-form）。
// lines 是可以挂的线 [{id, name}]，seeds 是已经埋下、还没收的伏笔 [{id, what}]，由页面取了传进来；submit(字段字典) 抛错就在表单里显示。
export default {
  props: {
    lines: { type: Array, required: true },
    seeds: { type: Array, required: true },
    kinds: { type: Array, required: true }, // 挂线时的种类：伏笔 / 进展 / 收束
    submit: { type: Function, required: true },
  },
  emits: ["done", "cancel"],
  setup(props, { emit }) {
    const f = ref({ who: "", place: "", goal: "", conflict: "", outcome: "", change: "", why: "", note: "", plant: "", line_id: "", kind: props.kinds[1], close_seed_id: "" });
    const busy = ref(false);
    const error = ref("");
    const first = ref(null);
    onMounted(() => first.value.focus());

    async function onSubmit() {
      if (!f.value.goal.trim()) {
        error.value = BEATS.form.goalRequired;
        return;
      }
      busy.value = true;
      error.value = "";
      try {
        const kind = f.value.line_id ? f.value.kind : ""; // 不挂线时种类必须空
        await props.submit({ ...f.value, kind, line_id: f.value.line_id || null, close_seed_id: f.value.close_seed_id || null });
        emit("done");
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    return { L: BEATS.form, f, busy, error, first, onSubmit };
  },
  template: `
    <form class="name-form beat-form" @submit.prevent="onSubmit" @keydown.esc="$emit('cancel')">
      <div class="beat-form__pair">
        <input ref="first" v-model="f.who" class="field-input" type="text" maxlength="200" :placeholder="L.who" :aria-label="L.who">
        <input v-model="f.place" class="field-input" type="text" maxlength="200" :placeholder="L.place" :aria-label="L.place">
      </div>
      <input v-model="f.goal" class="field-input" type="text" maxlength="200" :placeholder="L.goal" :aria-label="L.goal" required>
      <input v-model="f.conflict" class="field-input" type="text" maxlength="200" :placeholder="L.conflict" :aria-label="L.conflict">
      <input v-model="f.outcome" class="field-input" type="text" maxlength="200" :placeholder="L.outcome" :aria-label="L.outcome">
      <input v-for="k in ['change', 'why', 'note']" :key="k" v-model="f[k]" class="field-input" type="text" maxlength="200" :placeholder="L[k]" :aria-label="L[k]">
      <input v-model="f.plant" class="field-input" type="text" maxlength="200" :placeholder="L.plant" :aria-label="L.plant">
      <div class="beat-form__pair">
        <select v-model="f.line_id" class="field-input" :aria-label="L.line">
          <option value="">{{ L.noLine }}</option>
          <option v-for="l in lines" :key="l.id" :value="l.id">{{ l.name }}</option>
        </select>
        <select v-if="f.line_id" v-model="f.kind" class="field-input" :aria-label="L.kind">
          <option v-for="k in kinds" :key="k" :value="k">{{ k }}</option>
        </select>
      </div>
      <select v-model="f.close_seed_id" class="field-input" :aria-label="L.close">
        <option value="">{{ L.noClose }}</option>
        <option v-for="s in seeds" :key="s.id" :value="s.id">收：{{ s.what }}</option>
      </select>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <div class="name-form__foot">
        <button type="button" class="soft-btn" @click="$emit('cancel')">取消</button>
        <button type="submit" class="soft-btn soft-btn--deep" :disabled="busy">{{ L.submit }}</button>
      </div>
    </form>`,
};
