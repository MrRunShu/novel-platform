import { computed } from "vue";
import { useWorld } from "./context.js";
import { CHANGE } from "./labels.js";

// 「变 N」小签：点了看这一样东西每次怎么变的。没变过、又已经有写好的章时写「添加变化」；都没有就不出现。
// track 是哪一样东西（见 changes.js）；corner：贴在牌的右上角。
export default {
  props: { track: { type: String, required: true }, changes: { type: Number, default: 0 }, last: { type: Number, default: 0 }, proposed: Boolean, corner: Boolean },
  setup(props) {
    const { book, readonly, drawer, openChanges } = useWorld();
    const written = computed(() => book.value.world.last_chapter > 0);
    const shown = computed(() => !readonly.value && (props.changes > 0 || props.proposed || (written.value && props.track !== "affiliation")));
    const fresh = computed(() => props.changes > 0 && props.last > 0 && props.last === book.value.world.last_chapter); // 最近一章刚变过：一个小绿点
    const on = computed(() => drawer.value?.track === props.track);
    return { shown, fresh, on, openChanges, CHANGE };
  },
  template: `
    <button v-if="shown" type="button" class="wp-mark" :class="{ 'wp-corner': corner, 'wp-fresh': fresh, 'wp-aim': proposed, 'wp-on': on }" :data-track="track"
            :title="CHANGE.markTip" @click.stop="openChanges(track)">{{ proposed ? CHANGE.proposed : CHANGE.mark(changes) }}</button>`,
};
