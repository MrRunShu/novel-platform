import { onBeforeUnmount, ref, watch } from "vue";
import { EDITS } from "../labels/base.js";

const SHOWN_MS = 2600;
const AFTER_HOVER_MS = 1200;

// 回执：左边一改，从顶框底下探出一行，过一会儿自己缩回去。还没缩回去时又改了几处，合成一行「新增 3 处」。
// 清单开着（quiet）就不出。
export default {
  props: { edits: { type: Object, required: true }, quiet: Boolean },
  emits: ["open"],
  setup(props) {
    const shown = ref(null); // { ids, id, kind, state, say, text }；缩回去的路上字还要在，所以另外记开没开
    const on = ref(false);
    let timer = 0;
    const hide = () => (clearTimeout(timer), (on.value = false));
    const later = (ms) => (clearTimeout(timer), (timer = setTimeout(hide, ms)));
    function write(ids) {
      const mine = props.edits.items.filter((x) => ids.includes(x.id));
      if (!mine.length) return hide();
      const [{ id, kind, state, text }] = mine;
      const name = mine.every((x) => x.kind === kind) ? EDITS.kind[kind] : EDITS.name;
      shown.value = { ids, id, kind, state, text, say: mine.length > 1 ? `${name} ${EDITS.count(mine.length)}` : name };
      on.value = true;
    }
    watch(() => props.edits, ({ news }, was) => {
      if (news !== was.news && !props.quiet) {
        write([...new Set([...news, ...(on.value ? shown.value.ids : [])])]);
        later(SHOWN_MS);
      } else if (on.value) write(shown.value.ids); // 刚改完就撤掉的，跟着减
    });
    watch(() => props.quiet, (now) => now && hide());
    onBeforeUnmount(() => clearTimeout(timer));
    return { shown, on, hold: () => clearTimeout(timer), later: () => on.value && later(AFTER_HOVER_MS), EDITS };
  },
  template: `
    <div class="ui-rcpt" :class="{ 'ui-rcpt--on': on }" role="status">
      <button v-if="shown" type="button" :tabindex="on ? null : -1" :aria-hidden="on ? null : true" :title="EDITS.open" @mouseenter="hold" @mouseleave="later" @click="$emit('open', shown.id)">
        <i class="ui-dot" :class="['ui-dot--' + shown.kind, 'ui-dot--' + shown.state]" aria-hidden="true"></i><b>{{ shown.say }}</b><span class="ui-one ui-serif">「{{ shown.text }}」</span></button></div>`,
};
