import { computed } from "vue";
import { Glyph, peekDraft } from "../ui/index.js";
import { originOf } from "./book.js";
import { useWorld } from "./context.js";
import { NAV } from "./labels.js";
import { draftKey } from "./newForms.js";

// 左边的目录：上面是蓝本（照什么建），下面是设定（有什么）。选中的是 blueprint｜systems｜种类的 id｜new-kind（正在新建一类：最下面多一行虚线）。
export default {
  components: { Glyph },
  props: {
    selected: { type: [String, Number], default: "" },
    previewName: { type: String, default: "" },
  },
  emits: ["select", "add"],
  setup(props) {
    const { book, readonly } = useWorld();
    const rows = computed(() =>
      book.value.world.kinds.flatMap((kind) => {
        const count = book.value.entriesOf(kind.id).length;
        const row = { key: kind.id, name: kind.name, initial: kind.initial || kind.name[0], tip: kind.lead, count, pending: readonly.value ? 0 : book.value.pendingOf(kind) };
        if (kind.builtin !== "rules") return [row];
        // 「力量与规则」是一行带两个缩进行：条目是规则，另一半是力量体系
        const systems = book.value.world.systems.length;
        return [
          { ...row, key: kind.id + ":all", go: kind.id, count: count + systems, pending: 0, parent: [kind.id, "systems"].includes(props.selected) },
          { ...row, name: NAV.rules, sub: true },
          { key: "systems", name: NAV.systems, tip: NAV.systemsTip, count: systems, pending: 0, sub: true },
        ];
      }),
    );
    const blueprint = computed(() => {
      const { world } = book.value;
      const n = world.requirements.want.length + world.requirements.no.length;
      return { name: props.previewName ? NAV.previewing(props.previewName) : originOf(world), note: props.previewName ? NAV.backToLibrary : NAV.blueprintSum(Object.keys(world.blueprint.mix).length, n), locked: world.has_written && !props.previewName };
    });
    const newName = computed(() => peekDraft(draftKey("kind"))?.fields.name.trim() || "");
    return { rows, blueprint, readonly, newName, NAV };
  },
  template: `
    <nav class="wp-cat" :aria-label="NAV.label" data-scroll>
      <button type="button" class="wp-bp" :class="{ 'wp-on': selected === 'blueprint' }" @click="$emit('select', 'blueprint')">
        <span class="wp-k1">{{ NAV.blueprint }}<span>{{ NAV.blueprintNote }}</span><span class="ui-sp"></span><Glyph v-if="blueprint.locked" name="lock" :size="13" :title="NAV.locked" /></span>
        <span class="wp-k2" :title="blueprint.name">{{ blueprint.name }}</span><span class="wp-k3">{{ blueprint.note }}</span></button>
      <div class="wp-cath"><b>{{ NAV.settings }}</b><span>{{ NAV.settingsNote }}</span></div>
      <button v-for="r in rows" :key="r.key" type="button" class="wp-cr" :class="{ 'wp-on': selected === r.key, 'wp-par': r.parent, 'wp-sub': r.sub }" :title="r.tip"
              :aria-current="selected === r.key ? 'true' : null" @click="$emit('select', r.go || r.key)">
        <span class="wp-g" aria-hidden="true">{{ r.sub ? '·' : r.initial }}</span><span class="wp-n">{{ r.name }}</span>
        <span><span v-if="r.pending" class="wp-pill" :title="NAV.pendingTip">{{ r.pending }}</span></span><span class="wp-c">{{ r.count }}</span></button>
      <div v-if="selected === 'new-kind'" class="wp-cr wp-crdraft"><span class="wp-g">＋</span><span class="wp-n">{{ newName || NAV.draftName }}</span><span></span><span class="wp-drafted">{{ NAV.draftNote }}</span></div>
      <button v-else-if="!readonly" type="button" class="wp-cr wp-nkb" :title="NAV.newKindTip" @click="$emit('add')"><span class="wp-g wp-none">＋</span><span class="wp-n">{{ NAV.newKind }}</span></button>
    </nav>`,
};
