import { computed, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { PROVIDER } from "../labels/settings.js";
import { ResultMark } from "../ui/index.js";
import { searchModels } from "./modelOptions.js";

const SEARCH_OVER = 8; // 模型多于这么多才出搜索框
const LIST_MAX = 60; // 一次最多列这么多，其余请搜索
// 服务商名字前的小方块：上面的字和底色。表里没有的（以后新加的服务商）用名字的第一个字、灰底
const SQUARES = {
  deepseek: ["D", "#4E6E8E"], claude: ["C", "#B5714E"], openai: ["O", "#3F4A44"], google: ["G", "#5E8B70"], qwen: ["千", "#6E6A5C"],
  kimi: ["K", "#34413A"], zhipu: ["智", "#4E8C84"], openrouter: ["R", "#A9713F"], local: ["本", "#8A8A35"], custom: ["＋", "#8D978F"],
};

// 「服务商」一页：左边十家的单子，右边是选中那家的连接状态和模型。
// 密钥只在这个组件里停留到按下「验证并保存」，交出去以后就清掉；已保存的密钥只显示末四位。
export default {
  components: { ResultMark },
  props: {
    providers: { type: Array, required: true }, // 设置数据里的 providers
    defaultUsing: { type: Object, default: null }, // 设置数据里的 default.using：现在的默认模型是哪家的哪个
    busy: { type: Object, default: null }, // { where: "connect" | "model", provider }：哪一家的哪个动作正在等后端
    // 上一个动作的结果：{ where: "connect" | "model", provider, ok, text }。每次给一个新对象。
    // 连接成功靠它知道（ok 为真就收起输入框、清掉密钥），失败的原因只显示在它说的那一家名下
    outcome: { type: Object, default: null },
  },
  emits: ["connect", "disconnect", "add-model", "remove-model", "default", "favorite", "open-site"],
  setup(props, { emit }) {
    const currentId = ref((props.providers.find((p) => p.connected) || props.providers[0])?.id || "");
    const provider = computed(() => props.providers.find((p) => p.id === currentId.value) || props.providers[0]);
    const changing = ref(false); // 已连接的一家点了「更换」
    const asking = ref(false); // 「移除」的原地确认
    const key = ref("");
    const url = ref("");
    const visible = ref(false);
    const query = ref("");
    const newName = ref("");
    const reset = () => {
      changing.value = asking.value = visible.value = false;
      key.value = query.value = newName.value = "";
      url.value = provider.value?.base_url || "";
    };
    watch(currentId, reset, { immediate: true });
    // 连上了：收起输入框，密钥不再留在页面里（换去看别家时 reset 已经清过一次）
    watch(() => props.outcome, (now) => now && now.ok && now.where === "connect" && now.provider === currentId.value && reset());
    const cancelChange = () => reset();
    const waiting = (where) => !!props.busy && props.busy.where === where && props.busy.provider === currentId.value;
    const failed = (where) => (props.outcome && !props.outcome.ok && props.outcome.where === where && props.outcome.provider === currentId.value ? props.outcome.text : "");
    const typing = computed(() => !provider.value.connected || changing.value);
    const needsUrl = computed(() => !provider.value.needs_key || !provider.value.default_url);
    const canConnect = computed(
      () => !provider.value.missing_package && !waiting("connect") && (!provider.value.needs_key || !!key.value.trim()) && (!!provider.value.default_url || !!url.value.trim()),
    );
    const connect = () => canConnect.value && emit("connect", { provider: provider.value.id, key: key.value.trim(), base_url: url.value.trim() });
    const isDefault = (m) => props.defaultUsing?.provider === provider.value.id && props.defaultUsing?.model === m.name;
    const isFavorite = (m) => (provider.value.favorites || []).includes(m.name);
    const found = computed(() => {
      const hits = searchModels(provider.value.models, query.value);
      return [...hits].sort((a, b) => isFavorite(b) - isFavorite(a)); // 选中的留在原位，不往前跳
    });
    const shown = computed(() => found.value.filter((m, i) => i < LIST_MAX || isDefault(m))); // 单子太长时，选中的那个也总看得到
    const addModel = (name) => {
      const text = name.trim();
      if (text) emit("add-model", { provider: provider.value.id, name: text, context: null });
    };
    const setContext = (m, text) => {
      const n = Number(text.trim());
      const context = text.trim() && Number.isInteger(n) && n > 0 ? n : null;
      if (context !== (m.context || null)) emit("add-model", { provider: provider.value.id, name: m.name, context });
    };
    const remove = () => {
      asking.value = false;
      emit("disconnect", provider.value.id);
    };
    const square = (p) => SQUARES[p.id] || [[...p.label][0], "#8D978F"];
    return {
      currentId, provider, changing, asking, key, url, visible, query, newName, typing, needsUrl, canConnect, connect, isDefault, isFavorite, found, shown, addModel, setContext,
      remove, square, cancelChange, waiting, failed, PROVIDER, SEARCH_OVER, LIST_MAX, COMMON,
    };
  },
  template: `
    <div class="st-body">
      <div class="st-list" role="list" data-scroll="list">
        <button v-for="p in providers" :key="p.id" type="button" class="st-prov" :class="{ 'st-prov--on': p.id === currentId }" :aria-current="p.id === currentId"
                @click="currentId = p.id"><i class="st-ini" :style="{ background: square(p)[1] }" aria-hidden="true">{{ square(p)[0] }}</i><span class="ui-one">{{ p.label }}</span>
          <ResultMark v-if="p.connected" kind="ok" :title="PROVIDER.connected" /></button>
      </div>
      <div class="st-pane" data-scroll="list">
        <div class="st-title"><b>{{ provider.label }}</b><span v-if="PROVIDER.note[provider.id]">{{ PROVIDER.note[provider.id] }}</span></div>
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
              <button v-if="changing" type="button" class="ui-b2" @click="cancelChange">{{ COMMON.cancel }}</button></div></div>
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

          <div class="st-f"><span class="st-f__label">{{ PROVIDER.models }}</span>
            <div v-if="provider.models.length > SEARCH_OVER" class="st-search">
              <input v-model="query" class="ui-in" type="search" :aria-label="PROVIDER.search" :placeholder="PROVIDER.search"></div>
            <template v-if="!provider.models.length">
              <div class="st-nolist">{{ PROVIDER.noList }}</div>
              <div class="st-search">
                <input v-model="newName" class="ui-in" type="text" :aria-label="PROVIDER.modelName" :placeholder="PROVIDER.modelName" @keydown.enter="!$event.isComposing && addModel(newName)">
                <button type="button" class="ui-b1" :disabled="!newName.trim() || waiting('model')" @click="addModel(newName)">{{ waiting('model') ? PROVIDER.adding : PROVIDER.add }}</button></div>
            </template>
            <div v-if="failed('model')" class="st-err" role="alert">{{ failed('model') }}</div>
            <div v-if="provider.models.length" class="st-models" data-scroll="list">
              <div v-for="m in shown" :key="m.name" class="st-model" :class="{ 'st-model--own': m.own }">
                <button type="button" class="st-model__pick" :class="{ 'st-model__pick--on': isDefault(m) }" :title="m.name" :aria-pressed="isDefault(m)"
                        @click="!isDefault(m) && $emit('default', { provider: provider.id, model: m.name })">
                  <i class="st-model__radio"></i><span class="st-model__name">{{ m.name }}</span><small v-if="isDefault(m)" class="st-model__tag">{{ PROVIDER.isDefault }}</small></button>
                <button type="button" class="st-model__star" :class="{ 'st-model__star--on': isFavorite(m) }" :aria-pressed="isFavorite(m)" :aria-label="PROVIDER.favorite" :title="PROVIDER.favorite"
                        @click="$emit('favorite', { provider: provider.id, name: m.name, on: !isFavorite(m) })">{{ isFavorite(m) ? '★' : '☆' }}</button>
                <template v-if="m.own">
                  <input class="st-model__ctx" type="text" inputmode="numeric" :aria-label="PROVIDER.contextLabel" :placeholder="PROVIDER.context" :value="m.context || ''"
                         @change="setContext(m, $event.target.value)">
                  <button type="button" class="st-model__rm" :aria-label="COMMON.takeOut" :title="COMMON.takeOut"
                          @click="$emit('remove-model', { provider: provider.id, name: m.name })">×</button>
                </template>
              </div>
              <button v-if="query.trim() && !found.length" type="button" class="st-models__add" @click="addModel(query)">{{ PROVIDER.addFound(query.trim()) }}</button>
              <div v-if="found.length > shown.length" class="st-models__more">{{ PROVIDER.rest(found.length - shown.length) }}</div>
            </div>
          </div>
        </template>
        <div class="st-note">{{ PROVIDER.foot }}</div>
      </div>
    </div>`,
};
