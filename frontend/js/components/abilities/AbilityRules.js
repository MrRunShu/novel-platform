import { computed, ref } from "vue";
import { errorText } from "../../api.js";
import { ABILITIES } from "../../labels.js";
import { snippet } from "../../format.js";
import { setQuote } from "../../stores/chat.js";

// 规则：这个世界不能违反的规矩，写每一章都交给 AI。一条一块（名字＋两行说明）；双击打开读，"修改"才进编辑；
// 每条悬停出"引用／修改／删除"，删除要再点一次"确认删除"。没有规则时是一张引导卡。
const focus = { mounted: (el) => el.focus() };

export default {
  directives: { focus },
  props: {
    rules: { type: Array, required: true },
    update: { type: Function, required: true }, // (改法) => Promise
    target: { type: String, required: true },
    ask: { type: Function, required: true }, // (话) 把"让 AI 写"的请求发进聊天
  },
  setup(props) {
    const R = ABILITIES.rules;
    const openId = ref(""); // 正在读的那条
    const form = ref(null); // 正在写的：{id（空串是新增）, name, text}
    const askId = ref(""); // 正在问"确认删除"的那条
    const error = ref("");
    const busy = ref(false);
    const idle = computed(() => !form.value && !openId.value);

    async function run(change) {
      busy.value = true;
      error.value = "";
      try {
        return await props.update(change);
      } catch (e) {
        error.value = errorText(e);
        return null;
      } finally {
        busy.value = false;
      }
    }
    function startEdit(rule) {
      form.value = { id: rule?.id ?? "", name: rule?.name ?? "", text: rule?.text ?? "" };
      error.value = "";
    }
    async function save() {
      const { id, name, text } = form.value;
      if (!name.trim()) return void (error.value = R.nameHolder);
      const saved = await run((d) => {
        const mine = d.rules.find((r) => r.id === id);
        if (mine) Object.assign(mine, { name: name.trim(), text });
        else d.rules.push({ id: "", name: name.trim(), text });
      });
      if (saved) {
        if (id) openId.value = id;
        form.value = null;
      }
    }
    function cancel() {
      form.value = null;
      error.value = "";
    }
    async function remove(id) {
      askId.value = "";
      if (await run((d) => (d.rules = d.rules.filter((r) => r.id !== id)))) openId.value = "";
    }
    const quote = (rule) => setQuote({ ref: props.target, text: `${ABILITIES.rules.title} · ${rule.name}：${snippet(rule.text)}` });
    const askAi = () => props.ask(ABILITIES.aiAsk.rules);
    return { L: ABILITIES, R, openId, form, askId, error, busy, idle, startEdit, save, cancel, remove, quote, askAi };
  },
  template: `
    <div class="abil-rules">
      <div v-if="!rules.length && !form" class="abil-rules__empty">
        <span class="abil-rules__empty-title">{{ R.emptyTitle }}</span>
        <span class="abil-rules__empty-hint">{{ R.emptyHint }}</span>
        <span class="abil-rules__empty-acts">
          <button type="button" class="abil-ai" @click="askAi">{{ R.askAi }}</button>
          <button type="button" class="abil-pill abil-pill--lg" @click="startEdit(null)">{{ R.own }}</button>
        </span>
      </div>
      <template v-for="r in rules" :key="r.id">
        <div v-if="form?.id === r.id" class="abil-rule-card">
          <div class="abil-rule-card__bar"><span class="abil-det__kicker">{{ R.kicker }}</span><span class="abil-det__space"></span>
            <button type="button" class="abil-pill abil-pill--lg" :disabled="busy" @click="cancel">{{ L.cancel }}</button>
            <button type="button" class="abil-pill abil-pill--lg abil-pill--deep" :disabled="busy" @click="save">{{ L.save }}</button></div>
          <input v-focus v-model="form.name" type="text" class="abil-rule-card__name" maxlength="60" :placeholder="R.nameHolder" :aria-label="R.nameAria">
          <textarea v-model="form.text" class="abil-rule-card__text" :placeholder="R.textHolder" :aria-label="R.textAria"></textarea>
        </div>
        <div v-else-if="openId === r.id" class="abil-rule-card">
          <div class="abil-rule-card__bar"><span class="abil-det__kicker">{{ R.kicker }}</span><span class="abil-det__space"></span>
            <template v-if="askId !== r.id">
              <button type="button" class="abil-pill abil-pill--lg" @click="openId = ''">{{ L.collapse }}</button>
              <button type="button" class="abil-pill abil-pill--lg" @click="quote(r)">{{ L.quote }}</button>
              <button type="button" class="abil-pill abil-pill--lg" @click="startEdit(r)">{{ L.edit }}</button>
              <button type="button" class="abil-pill abil-pill--lg abil-pill--danger" @click="askId = r.id">{{ R.delete }}</button>
            </template>
            <template v-else>
              <span class="abil-rule__ask">{{ R.askDelete }}</span>
              <button type="button" class="abil-pill abil-pill--lg" @click="askId = ''">{{ L.cancel }}</button>
              <button type="button" class="abil-pill abil-pill--lg abil-pill--danger-on" :disabled="busy" @click="remove(r.id)">{{ R.confirmDelete }}</button>
            </template></div>
          <h3 class="abil-rule-card__title">{{ r.name }}</h3>
          <p class="abil-rule-card__body">{{ r.text }}</p>
        </div>
        <div v-else class="abil-rule" :title="R.open" @dblclick="openId = r.id">
          <span class="abil-rule__name"><span class="abil-rule__dot" aria-hidden="true"></span>{{ r.name }}</span>
          <span class="abil-rule__text">{{ r.text }}</span>
          <span class="abil-rule__acts">
            <template v-if="askId !== r.id">
              <button type="button" class="abil-pill" @click="quote(r)">{{ L.quote }}</button>
              <button type="button" class="abil-pill" @click="startEdit(r)">{{ L.edit }}</button>
              <button type="button" class="abil-pill abil-pill--danger" :aria-label="R.delete" @click="askId = r.id">{{ R.delete }}</button>
            </template>
            <template v-else>
              <button type="button" class="abil-pill" @click="askId = ''">{{ L.cancel }}</button>
              <button type="button" class="abil-pill abil-pill--danger-on" :disabled="busy" @click="remove(r.id)">{{ R.confirmDelete }}</button>
            </template>
          </span>
        </div>
      </template>
      <div v-if="form && !form.id" class="abil-rule-card">
        <div class="abil-rule-card__bar"><span class="abil-det__kicker">{{ R.kicker }}</span><span class="abil-det__space"></span>
          <button type="button" class="abil-pill abil-pill--lg" :disabled="busy" @click="cancel">{{ L.cancel }}</button>
          <button type="button" class="abil-pill abil-pill--lg abil-pill--deep" :disabled="busy" @click="save">{{ L.save }}</button></div>
        <input v-focus v-model="form.name" type="text" class="abil-rule-card__name" maxlength="60" :placeholder="R.nameHolder" :aria-label="R.nameAria">
        <textarea v-model="form.text" class="abil-rule-card__text" :placeholder="R.textHolder" :aria-label="R.textAria"></textarea>
      </div>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <button v-if="idle && rules.length" type="button" class="abil-rules__add" @click="startEdit(null)">{{ R.add }}</button>
    </div>`,
};
