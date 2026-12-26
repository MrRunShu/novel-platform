import { computed } from "vue";
import { ABOUT, TEMPLATES } from "../worldtemplates/labels.js";
import { sizeOf } from "../worldtemplates/library.js";
import { useWorld } from "./context.js";
import { BLUEPRINT, PAGE } from "./labels.js";

// 一份模板的简介：先写和相近的有什么不同，再写世界、主角、力量、看点。预览和使用都在这里
export default {
  props: { template: { type: Object, required: true }, badge: { type: Object, default: null }, useText: { type: String, required: true }, inUse: Boolean, chosen: Boolean, locked: Boolean },
  emits: ["preview", "use", "group"],
  setup(props) {
    const rows = computed(() => Object.entries(ABOUT).map(([key, name]) => ({ key, name, text: props.template.about[key] })).filter((r) => r.text));
    const size = computed(() => BLUEPRINT.size(sizeOf(props.template.parts)));
    return { rows, size, busyRef: useWorld().busyRef, BLUEPRINT, PAGE, TEMPLATES };
  },
  template: `
    <div class="wt-kick">{{ BLUEPRINT.intro }}</div>
    <div class="wt-ih"><span class="wp-tc" aria-hidden="true">{{ template.initial }}</span>
      <div class="wp-grow"><div class="wt-in"><span>{{ template.name }}</span><span v-if="badge" class="wt-badge" :class="badge.look">{{ badge.text }}</span></div>
        <div class="wt-at">{{ BLUEPRINT.placed }}<button v-for="g in template.groups" :key="g.id" type="button" :title="BLUEPRINT.toGroup" @click="$emit('group', g.id)">{{ g.name }}</button></div></div></div>
    <div class="wt-io">{{ template.one }}</div>
    <div class="wt-ia"><span>{{ size }}</span>
      <button type="button" class="ui-b2" :disabled="busyRef" @click="$emit('preview')">{{ busyRef === 'preview:' + template.id ? PAGE.loading : TEMPLATES.preview }}</button>
      <button v-if="!locked" type="button" :class="chosen ? 'ui-b2' : 'ui-b1'" :title="chosen ? BLUEPRINT.unuseTip : null" :disabled="busyRef || inUse" @click="$emit('use')">{{ useText }}</button></div>
    <div class="wt-cap">{{ locked ? BLUEPRINT.lockedIntro : BLUEPRINT.introHint }}</div>
    <div v-if="rows.length" class="wt-about"><div v-for="r in rows" :key="r.key" :class="{ 'wt-diff': r.key === 'differs' }"><span>{{ r.name }}</span><span>{{ r.text }}</span></div></div>`,
};
