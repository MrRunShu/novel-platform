import { computed } from "vue";
import { PROVIDER, TASKS } from "../labels/settings.js";
import { Glyph, SelectMenu } from "../ui/index.js";
import { effortOf, menuModels, modelKey, ownModel, parseKey } from "./modelOptions.js";
import ProviderIcon from "./ProviderIcon.js";

const COMPACT_STEPS = [20, 40, 60, 70, 80, 90];
const RECOMMENDED = "auto"; // 下拉里「推荐」那一项的值；存的时候是 null
const MORE = { value: "more", label: TASKS.more }; // 不是模型，选它是去「服务商」一页

// 「模型分配」一页：默认模型、六项任务各用哪个模型和思考强度、自动压缩对话。
// 可选的模型不足两个时六行锁住：分开指定没有意义。
export default {
  components: { Glyph, ProviderIcon, SelectMenu },
  props: { settings: { type: Object, required: true } },
  emits: ["default", "assign", "compact", "go-providers"],
  setup(props, { emit }) {
    // 收藏的在各家自己那一组里排前面
    const optionsWith = (current) => {
      const all = menuModels(props.settings, current).map((m) => ({ value: m.value, label: m.model, note: m.gone ? PROVIDER.gone : "", group: m.providerLabel, provider: m.provider }));
      return props.settings.providers.flatMap((p) => all.filter((m) => m.provider === p.id));
    };
    const defaultModel = computed(() => {
      const { chosen, using } = props.settings.default;
      const { provider, model } = chosen.model ? chosen : using || chosen;
      return { provider, model };
    });
    const defaultValue = computed(() => modelKey(defaultModel.value.provider, defaultModel.value.model));
    const models = computed(() => optionsWith(defaultValue.value));
    const locked = computed(() => models.value.length < 2);
    const defaultEffort = computed(() => effortOf(props.settings));
    const rows = computed(() =>
      TASKS.rows.map((row) => {
        const own = ownModel(props.settings, row.id);
        const value = modelKey(own.provider, own.model);
        return { ...row, own, value, options: [{ value: "", label: TASKS.useDefault }, ...optionsWith(value), MORE], effort: effortOf(props.settings, row.id) };
      }),
    );
    const compactOptions = computed(() => [
      { value: RECOMMENDED, label: TASKS.recommended(props.settings.tasks.chat.using?.recommended_percent) },
      ...COMPACT_STEPS.map((n) => ({ value: n, label: n + "%" })),
      { value: "off", label: TASKS.off },
    ]);
    // 换模型时强度清掉（新模型不一定有那一档）；只改强度时带上已经选的家和模型，不能把「用默认」变成写死
    const setDefault = (key) => (key === MORE.value ? emit("go-providers") : emit("default", { ...parseKey(key), effort: "" }));
    const setDefaultEffort = (effort) => emit("default", { ...defaultModel.value, effort });
    const setModel = (row, key) => (key === MORE.value ? emit("go-providers") : emit("assign", { task: row.id, ...parseKey(key), effort: "" }));
    const setEffort = (row, effort) => emit("assign", { task: row.id, ...row.own, effort });
    const setCompact = (value) => emit("compact", value === RECOMMENDED ? null : value);
    return { models, locked, defaultValue, defaultEffort, rows, compactOptions, setDefault, setDefaultEffort, setModel, setEffort, setCompact, TASKS, RECOMMENDED, MORE };
  },
  template: `
    <div class="st-body">
      <div class="st-row st-row--head" aria-hidden="true"><span></span><span>{{ TASKS.model }}</span><span>{{ TASKS.effort }}</span></div>
      <div class="st-row st-block"><div class="st-row__text"><b>{{ TASKS.default }}</b><span>{{ TASKS.defaultNote }}</span></div>
        <SelectMenu class="st-row__model st-more" :options="[...models, MORE]" :model-value="defaultValue" :label="TASKS.default" :placeholder="TASKS.none" :disabled="!models.length" @update:model-value="setDefault">
          <template #icon="{ option }"><ProviderIcon :id="option.provider" :name="option.group" /></template></SelectMenu>
        <SelectMenu class="st-row__effort" :options="defaultEffort.options" :model-value="defaultEffort.value" :text="defaultEffort.text" :label="TASKS.default + ' · ' + TASKS.effort"
                    :disabled="!defaultEffort.options.length" :look="defaultEffort.options.length ? '' : 'quiet'" align-right @update:model-value="setDefaultEffort" /></div>
      <div class="st-jobs">
        <div v-for="r in rows" :key="r.id" class="st-row st-job"><div class="st-row__text"><b>{{ r.name }}</b><span>{{ r.note }}</span></div>
          <SelectMenu class="st-row__model st-more" :options="r.options" :model-value="r.value" :label="r.name" :disabled="locked" :look="r.own.model ? 'own' : 'quiet'" @update:model-value="setModel(r, $event)">
            <template #icon="{ option }"><ProviderIcon v-if="option.provider" :id="option.provider" :name="option.group" /></template></SelectMenu>
          <SelectMenu class="st-row__effort" :options="r.effort.options" :model-value="r.effort.value" :text="r.effort.text" :label="r.name + ' · ' + TASKS.effort"
                      :disabled="locked || !r.effort.options.length" :look="r.effort.own ? 'own' : 'quiet'" align-right @update:model-value="setEffort(r, $event)" />
          <Glyph v-if="locked" name="lock" class="st-job__lock" />
        </div>
      </div>
      <div class="st-row st-block"><div class="st-row__text"><b>{{ TASKS.compact }}</b><span>{{ settings.compact_at === 'off' ? TASKS.compactOffNote : TASKS.compactNote }}</span></div>
        <SelectMenu class="st-row__model" :options="compactOptions" :model-value="settings.compact_at == null ? RECOMMENDED : settings.compact_at" :label="TASKS.compact"
                    @update:model-value="setCompact" /></div>
      <div class="st-note">{{ !locked ? TASKS.free : models.length ? TASKS.lockedOne : TASKS.lockedNone }}
        <button v-if="locked" type="button" class="st-link st-link--inline" @click="$emit('go-providers')">{{ TASKS.goProviders }}</button>
        <span v-if="settings.skill_search && !settings.skill_search.enabled"> {{ settings.skill_search.problem }}</span></div>
    </div>`,
};
