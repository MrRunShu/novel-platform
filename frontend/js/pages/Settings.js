import { computed, onMounted, ref, watch } from "vue";
import ConfirmDialog from "../components/ConfirmDialog.js";
import ErrorNotice from "../components/ErrorNotice.js";
import { api } from "../api.js";
import { useBusyAction } from "../busyAction.js";
import { SETTINGS } from "../labels.js";
import { changeSettings, loadSettings, settings, usableModels } from "../stores/settings.js";

// 设置：选服务商、填密钥、加模型、选默认模型。
export default {
  components: { ConfirmDialog, ErrorNotice },
  setup() {
    const id = ref("");
    const key = ref("");
    const url = ref("");
    const name = ref("");
    const context = ref("");
    const listed = ref([]); // 这家服务商报上来的模型 [{name, context}]
    const note = ref("");
    const { busy, error, run } = useBusyAction();

    onMounted(async () => {
      await loadSettings();
      const all = settings.data?.providers ?? [];
      id.value ||= (all.find((p) => p.connected) ?? all[0])?.id ?? "";
    });
    const provider = computed(() => settings.data?.providers.find((p) => p.id === id.value));
    const models = computed(usableModels);
    const chosen = computed(() => {
      const { provider: p, model } = settings.data.default.using ?? {};
      return p ? `${p} ${model}` : "";
    });
    const path = () => `/providers/${encodeURIComponent(id.value)}`;

    async function list(of) {
      const found = (await api("GET", `/settings/providers/${encodeURIComponent(of)}/models`)).models;
      if (of !== id.value) return; // 问的时候已经换到别家了
      listed.value = found ?? [];
      if (!found) note.value = SETTINGS.noList;
    }
    watch(id, (now) => {
      context.value = "";
      key.value = name.value = note.value = error.value = "";
      listed.value = [];
      url.value = provider.value?.base_url ?? "";
      if (provider.value?.connected) run(() => list(now));
    });

    const connect = () =>
      run(async () => {
        await changeSettings("PUT", path(), { key: key.value || null, base_url: url.value });
        key.value = "";
        await list(id.value);
      });
    const removing = ref(false);
    const disconnect = () =>
      run(async () => {
        removing.value = false;
        await changeSettings("DELETE", path());
        listed.value = [];
      });
    const addModel = () =>
      run(async () => {
        await changeSettings("PUT", `${path()}/models`, { name: name.value.trim(), context: Number(context.value) || null });
        name.value = context.value = "";
      });
    // 服务商说过这个模型能装多少，就先填上
    watch(name, (now) => {
      const known = listed.value.find((m) => m.name === now.trim());
      if (known) context.value = known.context ?? "";
    });
    const setDefault = (event) => {
      const { provider: p, model } = models.value.find((m) => m.key === event.target.value);
      return run(() => changeSettings("PUT", "/default", { provider: p, model }));
    };

    return { settings, loadSettings, id, key, url, name, context, listed, note, busy, error, provider, models, chosen, connect, removing, disconnect, addModel, setDefault, S: SETTINGS };
  },
  template: `
    <div class="page page--tight">
      <div class="page__head"><h1 class="page__title">{{ S.title }}</h1></div>
      <ErrorNotice v-if="settings.error" :text="settings.error" @retry="loadSettings" />
      <template v-if="provider">
        <section class="settings" :aria-label="S.providers">
          <label class="settings__field">{{ S.providers }}
            <select v-model="id" class="field-input" :disabled="busy">
              <option v-for="p in settings.data.providers" :key="p.id" :value="p.id">{{ p.label }}{{ p.connected ? ' ✓' : '' }}</option>
            </select>
          </label>
          <p v-if="provider.missing_package" class="form-error">{{ S.needPackage(provider.missing_package) }}</p>
          <form v-else class="settings" @submit.prevent="connect">
            <label v-if="provider.needs_key" class="settings__field">{{ S.key }}
              <input v-model="key" class="field-input" type="password" autocomplete="off" :placeholder="provider.has_key ? S.keyFilled(provider.key_tail) : S.keyPlaceholder">
            </label>
            <label class="settings__field">{{ S.url }}
              <input v-model="url" class="field-input" type="text" :placeholder="provider.default_url">
            </label>
            <div class="settings__row">
              <button type="submit" class="soft-btn soft-btn--deep" :disabled="busy || (provider.needs_key && !key.trim())">{{ busy ? S.verifying : S.verify }}</button>
              <button v-if="provider.connected" type="button" class="soft-btn soft-btn--warm" :disabled="busy" @click="removing = true">{{ S.remove }}</button>
              <span v-if="provider.connected">✓ {{ S.connected }}</span>
            </div>
          </form>
          <form v-if="provider.connected" class="settings__row" @submit.prevent="addModel">
            <input v-model="name" class="field-input" type="text" list="listed-models" :placeholder="S.modelName" :aria-label="S.modelName">
            <datalist id="listed-models"><option v-for="m in listed" :key="m.name" :value="m.name"></option></datalist>
            <input v-model="context" class="field-input" type="number" min="1" :placeholder="S.context" :aria-label="S.context">
            <button type="submit" class="soft-btn" :disabled="busy || !name.trim()">{{ S.addModel }}</button>
          </form>
          <p v-if="note" class="page__hint">{{ note }}</p>
          <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        </section>
        <section class="settings" :aria-label="S.defaultModel">
          <label class="settings__field">{{ S.defaultModel }}
            <select class="field-input" :value="chosen" :disabled="busy || !models.length" @change="setDefault">
              <option v-if="!models.length" value="">{{ S.noModel }}</option>
              <option v-for="m in models" :key="m.key" :value="m.key">{{ m.label }}</option>
            </select>
          </label>
          <p v-if="settings.data.skill_search.problem" class="page__hint">{{ settings.data.skill_search.problem }}</p>
          <p class="page__hint">{{ S.foot }}</p>
        </section>
        <ConfirmDialog v-if="removing" :title="S.removeTitle(provider.label)" :message="S.removeAsk(provider.label)" :confirm-label="S.remove" warm
                       @confirm="disconnect" @cancel="removing = false" />
      </template>
    </div>`,
};
