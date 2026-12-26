import { computed, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { PROVIDER } from "../labels/settings.js";
import { ResultMark } from "../ui/index.js";
import { searchModels } from "./modelOptions.js";
import ProviderIcon from "./ProviderIcon.js";

const SEARCH_OVER = 8; // 模型多于这么多才出搜索框；地址自己填的总是有：清单不一定全，要能搜不到就手动加
const LIST_MAX = 60; // 一次最多列这么多，其余请搜索

// 一家服务商：连接状态和模型。换一家要换一个新的（:key），填到一半的密钥不会带过去。
// 密钥只在这个组件里停留到按下「验证并保存」，交出去以后就清掉；已保存的密钥只显示末四位。
export default {
  components: { ProviderIcon, ResultMark },
  props: {
    provider: { type: Object, required: true }, // 设置数据里 providers 的一项
    defaultUsing: { type: Object, default: null }, // 设置数据里的 default.using：现在的默认模型是哪家的哪个
    busy: { type: Object, default: null }, // { where: "connect" | "model", provider }：哪一家的哪个动作正在等后端
    // 上一个动作的结果：{ where: "connect" | "model", provider, ok, text }。每次给一个新对象。
    // 连接成功靠它知道（ok 为真就收起输入框、清掉密钥），失败的原因只显示在它说的那一家名下
    outcome: { type: Object, default: null },
    refreshing: Boolean, // 正在后台问这家有哪些模型
  },
  emits: ["connect", "disconnect", "add-model", "remove-model", "default", "favorite", "refresh", "open-site"],
  setup(props, { emit }) {
    const changing = ref(false); // 已连接的一家点了「更换」
    const asking = ref(false); // 「移除」的原地确认
    const key = ref("");
    const url = ref(props.provider.base_url);
    const visible = ref(false);
    const query = ref("");
    const newName = ref("");
    const reset = () => {
      changing.value = asking.value = visible.value = false;
      key.value = query.value = newName.value = "";
      url.value = props.provider.base_url;
    };
    // 连上了：收起输入框，密钥不再留在页面里
    watch(() => props.outcome, (now) => now && now.ok && now.where === "connect" && now.provider === props.provider.id && reset());
    // 连着的一家：清单先用手上的，后台去问一次。隔多久才真的问，由后端管
    watch(() => props.provider.connected, (on) => on && emit("refresh", props.provider.id), { immediate: true });
    const waiting = (where) => !!props.busy && props.busy.where === where && props.busy.provider === props.provider.id;
    const failed = (where) => (props.outcome && !props.outcome.ok && props.outcome.where === where && props.outcome.provider === props.provider.id ? props.outcome.text : "");
    const typing = computed(() => !props.provider.connected || changing.value);
    const needsUrl = computed(() => !props.provider.needs_key || !props.provider.default_url);
    const canConnect = computed(
      () => !props.provider.missing_package && !waiting("connect") && (!props.provider.needs_key || !!key.value.trim()) && (!!props.provider.default_url || !!url.value.trim()),
    );
    const connect = () => canConnect.value && emit("connect", { provider: props.provider.id, key: key.value.trim(), base_url: url.value.trim() });
    const isDefault = (m) => props.defaultUsing?.provider === props.provider.id && props.defaultUsing?.model === m.name;
    const isFavorite = (m) => (props.provider.favorites || []).includes(m.name);
    const found = computed(() => {
      const hits = searchModels(props.provider.models, query.value);
      return [...hits].sort((a, b) => isFavorite(b) - isFavorite(a)); // 选中的留在原位，不往前跳
    });
    const shown = computed(() => found.value.filter((m, i) => i < LIST_MAX || isDefault(m))); // 单子太长时，选中的那个也总看得到
    // 手动加的能填长度；正在用的、谁都不知道多长的也能填，填了就算手动加的
    const asksContext = (m) => m.own || (m.in_use && !m.built_in && !m.context);
    const addModel = (name) => {
      const text = name.trim();
      if (text) emit("add-model", { provider: props.provider.id, name: text, context: null });
    };
    const setContext = (m, text) => {
      const n = Number(text.trim());
      const context = text.trim() && Number.isInteger(n) && n > 0 ? n : null;
      if (context !== (m.context || null)) emit("add-model", { provider: props.provider.id, name: m.name, context });
    };
    const remove = () => {
      asking.value = false;
      emit("disconnect", props.provider.id);
    };
    return {
      changing, asking, key, url, visible, query, newName, typing, needsUrl, canConnect, connect, isDefault, isFavorite, found, shown, asksContext, addModel, setContext,
      remove, reset, waiting, failed, PROVIDER, SEARCH_OVER, COMMON,
    };
  },
  template: `
    <div class="st-body" data-scroll="list">
      <div class="st-title"><ProviderIcon :id="provider.id" :name="provider.label" /><b>{{ provider.label }}</b><span v-if="PROVIDER.note[provider.id]">{{ PROVIDER.note[provider.id] }}</span></div>
      <div v-if="provider.missing_package" class="st-err" role="alert">{{ PROVIDER.needPackage(provider.missing_package) }}</div>

      <template v-if="typing">
        <label v-if="needsUrl" class="st-f"><span class="st-f__label">{{ PROVIDER.url }}</span>
          <input v-model="url" class="ui-in" type="url" :placeholder="provider.default_url || 'https://…/v1'" :aria-label="PROVIDER.url"></label>
        <div class="st-f">
          <span v-if="provider.needs_key" class="st-f__label">{{ PROVIDER.key }}
            <button v-if="provider.key_url" type="button" class="st-link" @click="$emit('open-site', provider.id)">{{ PROVIDER.getKey }}</button></span>
          <div class="st-key">
            <template v-if="provider.needs_key">
              <input v-model="key" class="ui-in" :type="visible ? 'text' : 'password'" autocomplete="off" spellcheck="false" :aria-label="PROVIDER.key" :placeholder="PROVIDER.keyPlaceholder"
                     @keydown.enter="connect">
              <button type="button" class="ui-lk ui-lk--gray" @click="visible = !visible">{{ visible ? PROVIDER.hide : PROVIDER.show }}</button></template>
            <span v-else class="ui-sp"></span>
            <button type="button" class="ui-b1" :disabled="!canConnect" @click="connect">{{ waiting('connect') ? PROVIDER.verifying : PROVIDER.verify }}</button>
            <button v-if="changing" type="button" class="ui-b2" @click="reset">{{ COMMON.cancel }}</button></div></div>
        <div v-if="failed('connect')" class="st-err" role="alert">{{ failed('connect') }}</div>
      </template>

      <template v-else>
        <div class="st-f"><span class="st-f__label">{{ provider.needs_key ? PROVIDER.key : PROVIDER.url }}</span>
          <div class="st-key st-key--saved">
            <code v-if="provider.needs_key">{{ provider.key_tail ? PROVIDER.keyTail(provider.key_tail) : PROVIDER.keyFilled }}</code>
            <code v-else class="st-key__path">{{ provider.base_url || provider.default_url }}</code>
            <span class="st-ok"><ResultMark kind="ok" />{{ PROVIDER.connected }}</span><span class="ui-sp"></span>
            <button type="button" class="ui-lk" @click="changing = true">{{ PROVIDER.change }}</button>
            <button type="button" class="ui-lk ui-lk--gray" @click="asking = true">{{ COMMON.takeOut }}</button>
          </div></div>
        <div v-if="asking" class="st-ask"><span>{{ PROVIDER.removeAsk(provider.label) }}</span>
          <button type="button" class="ui-b2 ui-b2--s" @click="asking = false">{{ COMMON.cancel }}</button>
          <button type="button" class="ui-b1 ui-b1--s" @click="remove">{{ COMMON.takeOut }}</button></div>

        <div class="st-f"><span class="st-f__label">{{ PROVIDER.models }}<small v-if="refreshing" class="st-updating" role="status">{{ PROVIDER.refreshing }}</small></span>
          <div v-if="provider.models.length > (needsUrl ? 0 : SEARCH_OVER)" class="st-search">
            <input v-model="query" class="ui-in" type="search" :aria-label="PROVIDER.search" :placeholder="PROVIDER.search"></div>
          <template v-if="!provider.models.length">
            <div class="st-nolist">{{ PROVIDER.noList }}</div>
            <div class="st-search">
              <input v-model="newName" class="ui-in" type="text" :aria-label="PROVIDER.modelName" :placeholder="PROVIDER.modelName" @keydown.enter="!$event.isComposing && addModel(newName)">
              <button type="button" class="ui-b1" :disabled="!newName.trim() || waiting('model')" @click="addModel(newName)">{{ waiting('model') ? PROVIDER.adding : PROVIDER.add }}</button></div>
          </template>
          <div v-if="failed('model')" class="st-err" role="alert">{{ failed('model') }}</div>
          <div v-if="provider.models.length" class="st-models" data-scroll="list">
            <div v-for="m in shown" :key="m.name" class="st-model" :class="{ 'st-model--own': asksContext(m), 'st-model--gone': m.gone }">
              <button type="button" class="st-model__pick" :class="{ 'st-model__pick--on': isDefault(m) }" :title="m.name" :aria-pressed="isDefault(m)" :disabled="m.gone && !isDefault(m)"
                      @click="!isDefault(m) && $emit('default', { provider: provider.id, model: m.name })">
                <i class="st-model__radio"></i><span class="st-model__name">{{ m.name }}</span><small v-if="m.gone" class="st-model__tag">{{ PROVIDER.gone }}</small><small v-if="isDefault(m)" class="st-model__tag">{{ PROVIDER.isDefault }}</small></button>
              <button type="button" class="st-model__star" :class="{ 'st-model__star--on': isFavorite(m) }" :aria-pressed="isFavorite(m)" :aria-label="PROVIDER.favorite" :title="PROVIDER.favorite"
                      @click="$emit('favorite', { provider: provider.id, name: m.name, on: !isFavorite(m) })">{{ isFavorite(m) ? '★' : '☆' }}</button>
              <template v-if="asksContext(m)">
                <input class="st-model__ctx" type="text" inputmode="numeric" :aria-label="PROVIDER.contextLabel" :placeholder="PROVIDER.context" :value="m.context || ''"
                       @change="setContext(m, $event.target.value)">
                <button v-if="m.own" type="button" class="st-model__rm" :aria-label="COMMON.takeOut" :title="COMMON.takeOut"
                        @click="$emit('remove-model', { provider: provider.id, name: m.name })">×</button>
              </template>
            </div>
            <button v-if="query.trim() && !found.length" type="button" class="st-models__add" @click="addModel(query)">{{ PROVIDER.addFound(query.trim()) }}</button>
            <div v-if="found.length > shown.length" class="st-models__more">{{ PROVIDER.rest(found.length - shown.length) }}</div>
          </div>
        </div>
      </template>
      <div class="st-note">{{ PROVIDER.foot }}</div>
    </div>`,
};
