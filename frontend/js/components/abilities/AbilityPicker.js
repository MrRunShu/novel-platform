import { computed, ref, watch } from "vue";
import { api, errorText } from "../../api.js";
import { listAt, refText } from "../../abilities/abilityTree.js";
import { ABILITIES } from "../../labels.js";

// 等级选择器（人物页状态"等级"的"改"、资源"设等级"共用）：体系 → 流派 → 层次 → 等级 → 进度，按层一层层点，
// 每层显示作者起的层名，选了"用数字"的项就直接填数。选好点"用这个"，发出 {ref, text}：
// ref 是 [体系 id, 各层选中的项 id…（数字在末尾）]，text 是给人看的路径（改名会跟着变，所以存的是 ref）。
export default {
  props: {
    novelId: { type: String, required: true },
    applies: { type: String, default: "person" }, // person：适用对象没排除人的体系；thing：适用对象不是人的体系
  },
  emits: ["pick"],
  setup(props, { emit }) {
    const P = ABILITIES.pick;
    const doc = ref(null);
    const error = ref("");
    const sel = ref([]);
    const num = ref("");

    watch(
      () => props.novelId,
      async (id) => {
        try {
          doc.value = await api("GET", `/novels/${encodeURIComponent(id)}/abilities`);
        } catch (e) {
          error.value = errorText(e);
        }
      },
      { immediate: true },
    );
    const forPerson = (s) => props.applies === "person" && (!s.applies_to || s.applies_to.includes("人"));
    const forThing = (s) => props.applies === "thing" && !s.applies_to.includes("人");
    const systems = computed(() => (doc.value?.systems ?? []).filter((s) => forPerson(s) || forThing(s)));

    // 一层一行：{label, options, picked}；选中的项用了数字，后面就是一个填数的行
    const steps = computed(() => {
      const out = [];
      for (let level = 0; ; level++) {
        const options = level === 0 ? systems.value : listAt(doc.value, sel.value, level);
        if (!options) break;
        const system = doc.value.systems.find((s) => s.id === sel.value[0]);
        out.push({ level, label: level === 0 ? P.system : system.layers[level - 1].name, options });
        const picked = options.find((n) => n.id === sel.value[level]);
        if (!picked) break;
        if (picked.range) {
          out.push({ level: level + 1, number: picked.range });
          break;
        }
      }
      return out;
    });
    const ranged = computed(() => steps.value.find((s) => s.number)?.number ?? null);
    // type=number 的输入框绑出来是数字（清空时是空串），统一转成串再判断
    const numValue = computed(() => (String(num.value ?? "").trim() === "" ? null : Number(num.value)));
    const numOk = computed(() => !ranged.value || numValue.value === null || (numValue.value >= ranged.value.start && numValue.value <= ranged.value.end));
    const ref_ = computed(() => (sel.value.length && numValue.value !== null && ranged.value ? [...sel.value, numValue.value] : [...sel.value]));
    const text = computed(() => (sel.value.length ? refText(doc.value, ref_.value) : ""));

    const choose = (level, id) => {
      sel.value = [...sel.value.slice(0, level), id];
      num.value = "";
    };
    const confirm = () => numOk.value && sel.value.length && emit("pick", { ref: ref_.value, text: text.value });
    return { P, doc, error, steps, systems, sel, num, numOk, text, choose, confirm, reset: () => ((sel.value = []), (num.value = "")) };
  },
  template: `
    <div class="abil-pick">
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <p v-else-if="doc && !systems.length" class="abil-pick__none">{{ P.none }}</p>
      <template v-else-if="doc">
        <div v-for="s in steps" :key="s.level" class="abil-pick__row">
          <span class="abil-pick__k">{{ s.number ? P.title : s.label }}</span>
          <span v-if="!s.number" class="abil-pick__opts">
            <button v-for="o in s.options" :key="o.id" type="button" class="abil-chip" :class="{ 'abil-chip--on': sel[s.level] === o.id }" :aria-pressed="sel[s.level] === o.id" @click="choose(s.level, o.id)">{{ o.name }}</button>
          </span>
          <span v-else class="abil-pick__opts">
            <input v-model="num" type="number" class="abil-det__num" :min="s.number.start" :max="s.number.end" :aria-label="P.numberAria" :placeholder="P.number(s.number.unit)">
            <span class="abil-det__faint">{{ s.number.start }}～{{ s.number.end }} {{ s.number.unit }}</span>
            <span v-if="!numOk" class="form-error">{{ P.outOfRange(s.number.start, s.number.end, s.number.unit) }}</span>
          </span>
        </div>
        <div class="abil-pick__foot">
          <span class="abil-pick__now">{{ text ? P.current + text : '' }}</span>
          <button type="button" class="soft-btn" :disabled="!sel.length" @click="reset">{{ P.clear }}</button>
          <button type="button" class="soft-btn soft-btn--deep" :disabled="!sel.length || !numOk" @click="confirm">{{ P.confirm }}</button>
        </div>
      </template>
    </div>`,
};
