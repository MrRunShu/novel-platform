import { computed, nextTick, ref } from "vue";
import { CHATBAR, TASKS } from "../labels/settings.js";
import { Glyph, useDismiss } from "../ui/index.js";
import { compactPercent, effortOf, menuModels, modelKey, shortTokens, usedPercent } from "../settings/modelOptions.js";
import ProviderIcon from "../settings/ProviderIcon.js";

const HIGH_AT = 85; // 用量到这个百分比变橙
const RING = 37.7; // 小圆环的周长（半径 6）

// 聊天输入框下面一栏：对话用的模型、思考强度、上下文用量。只管「对话」这一项，不动推演和写章用的模型。
// settings 是 GET /api/settings 的返回；这里不发请求。
export default {
  components: { Glyph, ProviderIcon },
  props: {
    settings: { type: Object, required: true },
    usedTokens: { type: Number, default: 0 }, // 这个对话已经用了多少
    compacting: Boolean,
  },
  emits: ["model", "effort", "more", "fill-context", "compact", "new-chat"],
  setup(props, { emit }) {
    const root = ref(null);
    const popup = ref(""); // model | effort | usage
    useDismiss(root, () => !!popup.value, () => (popup.value = ""));
    const using = computed(() => props.settings.tasks.chat.using);
    const toggle = (name) => (popup.value = popup.value === name ? "" : name);
    // 选中哪个，哪个就留在原位
    const models = computed(() => {
      const now = using.value ? modelKey(using.value.provider, using.value.model) : "";
      return menuModels(props.settings, now).map((m) => ({ ...m, on: m.value === now }));
    });
    const effort = computed(() => effortOf(props.settings, "chat"));
    // 「跟随默认」后面写默认模型现在是哪一档
    const effortNote = (value) => (value || !effort.value.follows ? TASKS.effortNote[value] : TASKS.efforts[props.settings.default.using?.effort || ""]);
    const percent = computed(() => usedPercent(props.usedTokens, using.value?.context));
    const usageText = computed(() => (percent.value == null ? CHATBAR.used(shortTokens(props.usedTokens)) : percent.value + "%"));
    const auto = computed(() => {
      const at = compactPercent(props.settings);
      return at === "off" ? CHATBAR.autoOff : at ? CHATBAR.autoAt(at) : "";
    });
    const pick = (event, payload) => {
      popup.value = "";
      emit(event, payload);
    };
    // 点正在用的那个只收起来：再存一次就成了单独选过，不再跟着默认模型
    const pickModel = (m) => (m.on ? toggle("model") : pick("model", { provider: m.provider, model: m.model }));
    async function openModels() {
      if (!using.value) return emit("more");
      toggle("model");
      await nextTick();
      root.value.querySelector(".ctb__list .ctb__opt--on")?.scrollIntoView({ block: "nearest" }); // 单子长要滚，打开就看得到现在用的
    }
    return { root, popup, using, toggle, models, effort, effortNote, percent, usageText, auto, pick, pickModel, openModels, CHATBAR, TASKS, HIGH_AT, RING };
  },
  template: `
    <div ref="root" class="ctb">
      <span class="ctb__wrap">
        <button type="button" class="ctb__btn" :class="{ 'ctb__btn--on': popup === 'model' }" :title="CHATBAR.model" :aria-expanded="popup === 'model'" @click="openModels">
          <ProviderIcon v-if="using" :id="using.provider" :name="using.provider_label" /><span class="ui-one">{{ using ? using.model : CHATBAR.noModel }}</span><Glyph name="down" :size="10" /></button>
        <div v-if="popup === 'model'" class="ctb__pop" role="menu" :aria-label="CHATBAR.model">
          <div class="ctb__hint">{{ CHATBAR.model }}</div>
          <div class="ctb__list" data-scroll="list"><button v-for="m in models" :key="m.value" type="button" role="menuitemradio" :aria-checked="m.on" class="ctb__opt" :class="{ 'ctb__opt--on': m.on }"
                  :title="m.providerLabel" @click="pickModel(m)"><ProviderIcon :id="m.provider" :name="m.providerLabel" /><span class="ui-one">{{ m.model }}</span><em>{{ m.on ? '✓' : '' }}</em></button></div>
          <button type="button" role="menuitem" class="ctb__opt ctb__opt--more" @click="pick('more')">{{ TASKS.more }}</button>
        </div>
      </span>
      <span v-if="using && effort.options.length" class="ctb__wrap">
        <button type="button" class="ctb__btn" :class="{ 'ctb__btn--on': popup === 'effort' }" :title="TASKS.effort" :aria-expanded="popup === 'effort'" @click="toggle('effort')">
          <span>{{ CHATBAR.effort(effort.text) }}</span><Glyph name="down" :size="10" /></button>
        <div v-if="popup === 'effort'" class="ctb__pop" role="menu" :aria-label="TASKS.effort">
          <button v-for="e in effort.options" :key="e.value" type="button" role="menuitemradio" :aria-checked="e.value === effort.value" class="ctb__opt"
                  :class="{ 'ctb__opt--on': e.value === effort.value }" @click="pick('effort', e.value)"><span>{{ e.label }}</span><small>{{ effortNote(e.value) }}</small><em>{{ e.value === effort.value ? '✓' : '' }}</em></button>
        </div>
      </span>
      <span class="ui-sp"></span>
      <span v-if="using" class="ctb__wrap">
        <button type="button" class="ctb__btn" :class="{ 'ctb__btn--on': popup === 'usage' }" :title="CHATBAR.usage" :aria-expanded="popup === 'usage'" @click="toggle('usage')">
          <svg v-if="percent != null" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
            <circle cx="8" cy="8" r="6" fill="none" stroke="#DEDACF" stroke-width="2.4"></circle>
            <circle cx="8" cy="8" r="6" fill="none" :stroke="percent >= HIGH_AT ? '#C77B30' : '#5E8B70'" stroke-width="2.4"
                    :stroke-dasharray="(RING * percent / 100).toFixed(1) + ' ' + RING" transform="rotate(-90 8 8)"></circle></svg>
          <span>{{ usageText }}</span></button>
        <div v-if="popup === 'usage'" class="ctb__pop ctb__pop--usage" role="dialog" :aria-label="CHATBAR.usage">
          <div class="ctb__usage-head"><b>{{ CHATBAR.usage }}</b><span>{{ usageText }}</span></div>
          <div v-if="percent != null" class="ctb__bar" :class="{ 'ctb__bar--high': percent >= HIGH_AT }"><i :style="{ width: percent + '%' }"></i></div>
          <div v-else class="ctb__note"><button type="button" class="st-link" @click="pick('fill-context')">{{ CHATBAR.fillContext }}</button></div>
          <div v-if="auto" class="ctb__note">{{ auto }}</div>
          <div class="ctb__acts">
            <button type="button" class="ui-b2 ui-b2--s" :disabled="compacting || !usedTokens" @click="pick('compact')">{{ compacting ? CHATBAR.compacting : CHATBAR.compact }}</button>
            <button type="button" class="ui-b2 ui-b2--s" @click="pick('new-chat')">{{ CHATBAR.newChat }}</button>
          </div>
        </div>
      </span>
    </div>`,
};
