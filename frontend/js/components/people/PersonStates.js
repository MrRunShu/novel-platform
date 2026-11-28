import { computed, ref } from "vue";
import { api, errorText } from "../../api.js";
import AbilityPicker from "../abilities/AbilityPicker.js";
import GradeLink from "./GradeLink.js";
import PendingActions from "../PendingActions.js";
import { GRADE_ITEM, PERSON } from "../../labels.js";
import { STANCES } from "../../stance.js";

// 人物页的"状态"：一行一项，项名加现在的值；换过的旧值划掉，写下是哪一章换的。
// "改"和"＋ 加一项状态"是同一份表单（改时项名固定），都是新记一行——后端按项名取最新的一行当现在的值。
export default {
  components: { AbilityPicker, GradeLink, PendingActions },
  props: {
    novelId: { type: String, required: true },
    personId: { type: String, required: true },
    states: { type: Array, required: true }, // sheet.states：{id, item, value, ref, label, history: [{value, ref, label}]}
    pending: { type: Array, default: () => [] }, // sheet.pending_states：AI 提的、等作者确认的状态 {id, item, value, ref, label}
    abilities: { type: Object, default: null }, // 整份能力与规则
    abilitiesDocId: { type: String, default: "" },
  },
  emits: ["changed"],
  setup(props, { emit }) {
    const form = ref(null); // {item, value, label, fixed, ref}；ref 是等级选择器选出来的引用（项名是"等级"时）
    const error = ref("");
    const busy = ref(false);
    const rows = computed(() =>
      props.states.map((s) => ({
        ...s,
        // 每个旧值旁边写的是"换成下一个值"的那一章：下一个值就是比它新的那一行
        olds: s.history.map((h, i) => ({ value: h.value, ref: h.ref, at: (i === 0 ? s.label : s.history[i - 1].label) || "" })),
      })),
    );
    const open = (row) => {
      error.value = "";
      form.value = row ? { item: row.item, value: row.value, label: "", fixed: true, ref: null } : { item: "", value: "", label: "", fixed: false, ref: null };
    };
    async function save() {
      const f = form.value;
      busy.value = true;
      error.value = "";
      try {
        await api("POST", `/novels/${encodeURIComponent(props.novelId)}/people/${encodeURIComponent(props.personId)}/states`, {
          item: f.item.trim(),
          value: f.value.trim(),
          label: f.label.trim(),
          ref: f.ref ?? undefined,
        });
        form.value = null;
        emit("changed");
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    const onPick = ({ ref: picked, text }) => Object.assign(form.value, { ref: picked, value: text });
    return { P: PERSON.states, STANCES, STANCE_ITEM: PERSON.stance, GRADE_ITEM, form, error, busy, rows, open, save, onPick };
  },
  template: `
    <section class="psec" :aria-label="P.title">
      <div class="psec__head"><span class="psec__title" role="heading" aria-level="2">{{ P.title }}</span><span class="psec__hint">{{ P.hint }}</span></div>
      <div v-for="s in rows" :key="s.id" class="prow pstate">
        <span class="pstate__k">{{ s.item }}</span>
        <div class="pstate__body">
          <span class="pstate__v"><GradeLink :novel-id="novelId" :abilities="abilities" :doc-id="abilitiesDocId" :grade-ref="s.ref" :fallback="s.value" /></span>
          <span v-for="(o, i) in s.olds" :key="i" class="pstate__old"><s><GradeLink :novel-id="novelId" :abilities="abilities" :doc-id="abilitiesDocId" :grade-ref="o.ref" :fallback="o.value" /></s><template v-if="o.at">　{{ P.changedAt(o.at) }}</template></span>
        </div>
        <button type="button" class="soft-btn pstate__edit" :aria-label="P.change + s.item" @click="open(s)">{{ P.change }}</button>
      </div>
      <div v-for="s in pending" :key="s.id" class="prow pstate pstate--pending">
        <span class="pstate__k">{{ s.item }}</span>
        <div class="pstate__body">
          <span class="pstate__v"><GradeLink :novel-id="novelId" :abilities="abilities" :doc-id="abilitiesDocId" :grade-ref="s.ref" :fallback="s.value" /></span>
          <span class="pres__ask-text">{{ P.pending }}</span>
        </div>
        <PendingActions :novel-id="novelId" :obj-id="s.id" @done="$emit('changed')" />
      </div>
      <p v-if="!rows.length && !pending.length && !form" class="psec__empty">{{ P.empty }}</p>
      <form v-if="form" class="pform" @submit.prevent="save">
        <label class="pform__row"><span class="pform__k">{{ P.item }}</span>
          <input v-model="form.item" type="text" class="pform__input" :readonly="form.fixed" :aria-label="P.item" maxlength="60" required></label>
        <label class="pform__row"><span class="pform__k">{{ P.value }}</span>
          <input v-model="form.value" type="text" class="pform__input" :aria-label="P.value" maxlength="200" required @input="form.ref = null">
          <span v-if="form.item === STANCE_ITEM" class="pform__opts"><button v-for="o in STANCES" :key="o" type="button" class="pform__opt" :class="{ 'pform__opt--on': form.value === o }" @click="form.value = o">{{ o }}</button></span></label>
        <AbilityPicker v-if="form.item.trim() === GRADE_ITEM && !form.ref" :novel-id="novelId" @pick="onPick" />
        <label class="pform__row"><span class="pform__k">{{ P.label }}</span>
          <input v-model="form.label" type="text" class="pform__input" :aria-label="P.label" maxlength="60"></label>
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <div class="pform__foot"><button type="button" class="soft-btn" :disabled="busy" @click="form = null">{{ P.cancel }}</button><button type="submit" class="soft-btn soft-btn--deep" :disabled="busy">{{ P.save }}</button></div>
      </form>
      <button v-else type="button" class="psec__add" @click="open(null)">{{ P.add }}</button>
    </section>`,
};
