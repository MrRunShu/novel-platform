import { computed } from "vue";
import { EditInPlace } from "../ui/index.js";
import { systemRef } from "./book.js";
import { useWorld } from "./context.js";
import { NEW, POWER } from "./labels.js";

const FACES = 3; // 一项后面最多列几个人

// 力量体系的一层：一列项，选中一项，右边那列从它身上展开。
export default {
  components: { EditInPlace },
  props: {
    system: { type: Object, required: true },
    depth: { type: Number, required: true },
    items: { type: Array, required: true },
    path: { type: Array, required: true }, // 选中的
    shown: { type: Array, required: true }, // 这几列是从哪几项展开的
    parent: { type: Object, default: null },
    draftName: { type: String, default: null }, // 正在这一列里新建一项
    unfold: { type: Number, default: 0 }, // 从上一列多高的地方展开；0 = 不放动画
    rename: { type: Function, required: true },
  },
  emits: ["select", "add", "share", "remove"],
  setup(props) {
    const { book, readonly } = useWorld();
    const layer = computed(() => props.system.layers[props.depth]);
    const chained = computed(() => props.items.some((x) => x.before != null));
    const rows = computed(() =>
      props.items.map((item) => {
        const path = [...props.shown.slice(0, props.depth), item.id];
        const people = book.value.onItem(props.system.id, path).map((x) => x.person);
        return { item, path, ref: systemRef(props.system.id, path), people, range: item.range ? `${item.range[0]}–${item.range[1]}${item.unit || ""}` : "" };
      }),
    );
    return { readonly, layer, chained, rows, FACES, NEW, POWER };
  },
  template: `
    <div class="wp-col" :class="{ 'wp-shared': layer.shared, 'wp-in': unfold }" :style="unfold ? { '--wp-from': unfold + 'px' } : null">
      <div class="wp-colh"><span class="wp-i">{{ depth + 1 }}</span>
        <EditInPlace :keep="'system:' + system.id + '/layer' + depth" :value="layer.name" :label="NEW.layer.name.label" :save="(name) => rename(depth, name)" :max="20" buttons required><template #view="{ edit }">
          <button type="button" class="wp-layername ui-one" :disabled="readonly" :title="readonly ? layer.name : POWER.renameLayer" @click="edit">{{ layer.name }}</button>
          <span class="wp-of ui-one">{{ layer.shared ? POWER.shared : parent ? POWER.under(parent.name) : '' }}</span><span class="ui-sp"></span>
          <template v-if="depth && !readonly">
            <button type="button" class="wp-shb" :class="{ 'wp-on': layer.shared }" :title="layer.shared ? POWER.unshareTip : POWER.shareTip" @click="$emit('share', depth)">{{ layer.shared ? POWER.shared : POWER.share }}</button>
            <button type="button" class="wp-shb wp-del" :title="POWER.removeLayer" :aria-label="POWER.removeLayer" @click="$emit('remove', depth)">×</button></template></template></EditInPlace></div>
      <div class="wp-coll" data-scroll>
        <button v-for="(r, i) in rows" :key="r.item.id" type="button" class="wp-ci" :data-card="r.ref" :title="r.item.name"
                :class="{ 'wp-on': path[depth] === r.item.id, 'wp-nochain': !chained, 'wp-first': i === 0, 'wp-last': i === rows.length - 1 }" @click="$emit('select', r.path, $event)">
          <span class="wp-rl"></span><span class="wp-nm">{{ r.item.name }}</span>
          <span class="wp-tl"><span v-if="r.range" class="ui-num">{{ r.range }}</span><span v-for="p in r.people.slice(0, FACES)" :key="p.id" class="wp-whoi" :title="p.name">{{ p.name[0] }}</span>
            <span v-if="r.people.length > FACES" class="ui-num">+{{ r.people.length - FACES }}</span></span></button>
        <div v-if="draftName !== null" class="wp-ci wp-cidraft"><span></span><span class="wp-nm">{{ draftName || NEW.item.draft }}</span></div>
        <button v-else-if="!readonly" type="button" class="wp-cadd" @click="$emit('add', depth)">{{ POWER.addItem }}</button>
      </div>
    </div>`,
};
