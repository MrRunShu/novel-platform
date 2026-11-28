import { computed, ref } from "vue";
import InlineName from "../InlineName.js";
import { autoGrow } from "../../autogrow.js";
import { errorText } from "../../api.js";
import { ABILITIES } from "../../labels.js";

// 一项的展开页：平时是读的样子（名字、小标签、说明按宋体排好），点"修改"才进编辑（说明变文字框，下面多一块"属性"）。
// save(patch) 收到 {text, predecessor, range}（体系是 {text, applies_to}）；rename(name)、drop 由上面做。
export default {
  components: { InlineName },
  directives: { autoGrow },
  props: {
    node: { type: Object, required: true },
    layerName: { type: String, required: true },
    isSystem: Boolean,
    siblings: { type: Array, default: () => [] }, // 同一层的其他项 [{id, name}]，前身只能从里面选
    tags: { type: Array, default: () => [] },
    save: { type: Function, required: true },
    rename: { type: Function, required: true },
  },
  emits: ["close", "quote", "ask-ai", "drop"],
  setup(props) {
    const D = ABILITIES.detail;
    const editing = ref(false);
    const busy = ref(false);
    const error = ref("");
    const draft = ref(null);
    const locked = computed(() => props.node.children?.length > 0); // 已经往下分，不能再用数字

    function start() {
      const n = props.node;
      draft.value = {
        text: n.text,
        applies_to: n.applies_to ?? "",
        from: n.predecessor?.item_id ?? "",
        how: n.predecessor?.note ?? "",
        start: n.range ? String(n.range.start) : "",
        end: n.range ? String(n.range.end) : "",
        unit: n.range?.unit ?? "",
      };
      error.value = "";
      editing.value = true;
    }
    function toPatch() {
      const d = draft.value;
      if (props.isSystem) return { text: d.text, applies_to: d.applies_to.trim() };
      const patch = { text: d.text, predecessor: d.from ? { item_id: d.from, note: d.how.trim() } : null };
      const [from, to] = [String(d.start ?? "").trim(), String(d.end ?? "").trim()]; // type=number 的输入框绑出来是数字
      if (props.node.children?.length || (from === "" && to === "")) return { ...patch, range: null };
      const [start, end] = [Number(from), Number(to)];
      if (from === "" || to === "" || Number.isNaN(start) || Number.isNaN(end) || start > end) throw new Error(D.numberOrder);
      return { ...patch, range: { start, end, ...(d.unit.trim() && { unit: d.unit.trim() }) } };
    }
    async function doSave() {
      busy.value = true;
      error.value = "";
      try {
        await props.save(toPatch());
        editing.value = false;
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    async function doRename(name) {
      if (!name) throw new Error(D.nameAria);
      await props.rename(name);
    }
    const pick = (id) => (draft.value.from = draft.value.from === id ? "" : id);
    return { L: ABILITIES, D, editing, busy, error, draft, locked, start, doSave, doRename, pick };
  },
  template: `
    <div class="abil-det">
      <div class="abil-det__inner">
        <div class="abil-det__bar">
          <span class="abil-det__kicker">{{ layerName }}</span><span class="abil-det__space"></span>
          <template v-if="!editing">
            <button type="button" class="abil-pill abil-pill--lg" @click="$emit('close')">{{ L.collapse }}</button>
            <button type="button" class="abil-pill abil-pill--lg" @click="$emit('quote')">{{ L.quote }}</button>
            <button type="button" class="abil-pill abil-pill--lg" @click="start">{{ L.edit }}</button>
          </template>
          <template v-else>
            <button type="button" class="abil-pill abil-pill--lg" :disabled="busy" @click="editing = false">{{ L.cancel }}</button>
            <button type="button" class="abil-pill abil-pill--lg abil-pill--deep" :disabled="busy" @click="doSave">{{ L.save }}</button>
          </template>
        </div>
        <div class="abil-det__head"><InlineName :value="node.name" :label="D.rename" :max="60" :save="doRename"><span class="abil-det__name">{{ node.name }}</span></InlineName></div>
        <span v-if="tags.length && !editing" class="abil-det__tags"><span v-for="t in tags" :key="t" class="abil-sum__tag">{{ t }}</span></span>
        <template v-if="!editing">
          <p v-if="node.text.trim()" class="abil-det__text">{{ node.text }}</p>
          <div v-else class="abil-det__none"><span>{{ D.emptyInvite }}</span><button type="button" class="abil-ai" @click="$emit('ask-ai')">{{ L.summary.askAi }}</button></div>
        </template>
        <template v-else>
          <textarea v-model="draft.text" v-auto-grow class="abil-det__editor" rows="6" :aria-label="D.textAria" :placeholder="D.textHolder"></textarea>
          <div class="abil-det__props">
            <span class="abil-det__h2">{{ D.props }}</span>
            <label v-if="isSystem" class="abil-det__row"><span class="abil-det__k">{{ D.target }}</span>
              <input v-model="draft.applies_to" type="text" class="abil-det__field" maxlength="30" :aria-label="D.target" :placeholder="D.targetHolder"></label>
            <template v-else>
              <div class="abil-det__col">
                <span class="abil-det__k">{{ D.from }} <span class="abil-det__faint">{{ D.fromHint }}</span></span>
                <span class="abil-det__chips">
                  <span v-if="!siblings.length" class="abil-det__faint">{{ D.fromNone }}</span>
                  <button v-for="s in siblings" :key="s.id" type="button" class="abil-chip" :class="{ 'abil-chip--on': draft.from === s.id }" :aria-pressed="draft.from === s.id" @click="pick(s.id)">{{ s.name }}</button>
                </span>
                <input v-if="draft.from" v-model="draft.how" type="text" class="abil-det__field abil-det__field--wide" maxlength="80" :aria-label="D.fromHowAria" :placeholder="D.fromHow">
              </div>
              <div class="abil-det__row abil-det__row--wrap">
                <span class="abil-det__k">{{ D.number }}</span>
                <span v-if="locked" class="abil-det__faint">{{ D.numberLocked }}</span>
                <template v-else>
                  <span class="abil-det__faint">{{ D.start }}</span><input v-model="draft.start" type="number" class="abil-det__num" :aria-label="D.start">
                  <span class="abil-det__faint">～</span>
                  <span class="abil-det__faint">{{ D.end }}</span><input v-model="draft.end" type="number" class="abil-det__num" :aria-label="D.end">
                  <span class="abil-det__faint">{{ D.unit }}</span><input v-model="draft.unit" type="text" class="abil-det__unit" maxlength="6" :aria-label="D.unit" placeholder="级">
                  <span class="abil-det__faint">{{ D.numberHint }}</span>
                </template>
              </div>
            </template>
          </div>
        </template>
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        <div class="abil-det__foot"><button type="button" class="abil-det__drop" @click="$emit('drop')">{{ D.drop }}</button></div>
      </div>
    </div>`,
};
