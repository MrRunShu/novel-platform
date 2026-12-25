import { ref } from "vue";
import { refOf } from "../ui/index.js";
import { useWorld } from "./context.js";
import { LIST } from "./labels.js";

// 一类最下面的「备用 N 条」：暂时用不上、AI 不读的条目，能启用回来。
export default {
  props: { entries: { type: Array, required: true } },
  setup() {
    const { attempt, actions, flash, busyRef } = useWorld();
    const open = ref(false);
    const use = (entry) => attempt(refOf("entry", entry.id), () => actions.setSpare(entry.id, false)).then((ok) => ok && flash(refOf("entry", entry.id), entry.name));
    return { open, use, busyRef, LIST };
  },
  template: `
    <div class="wp-spare">
      <button type="button" class="ui-lk ui-lk--gray" :title="LIST.spareTip" :aria-expanded="open" @click="open = !open">{{ LIST.spare(entries.length) }} {{ open ? '▾' : '▸' }}</button>
      <span class="wp-dim2">{{ LIST.spareNote }}</span>
      <template v-if="open"><span v-for="e in entries" :key="e.id" class="wp-sx"><span class="ui-one" :title="e.name">{{ e.name }}</span>
        <button type="button" :disabled="busyRef" @click="use(e)">{{ LIST.useSpare }}</button></span></template></div>`,
};
