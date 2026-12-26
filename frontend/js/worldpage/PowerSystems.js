import { computed, nextTick, ref, watch } from "vue";
import { isKept, peekDraft, refOf } from "../ui/index.js";
import { useWorld } from "./context.js";
import DraftForm from "./DraftForm.js";
import { ASK, NAV, POWER } from "./labels.js";
import { draftKey, newForm } from "./newForms.js";
import { MAX_LAYERS, addItem, addLayer, columnOf, itemAt, opened, removeLayer, renameLayer, toggleShared } from "./power.js";
import PowerColumn from "./PowerColumn.js";
import PowerDetail from "./PowerDetail.js";
import RefText from "./RefText.js";

// 力量体系：上面一排是各套，下面一列一层，最下面是选中那一项的介绍。
// at（v-model）= { systemId, path }：外面点引用跳过来时改它。整套提交，新的项由后端给 id。
export default {
  components: { DraftForm, PowerColumn, PowerDetail, RefText },
  props: { at: { type: Object, required: true } },
  emits: ["update:at"],
  setup(props, { emit }) {
    const { book, readonly, actions, askRemove, attempt, flash } = useWorld();
    const unfold = ref({ depth: 0, from: 0 });
    const systems = computed(() => book.value.world.systems);
    const system = computed(() => book.value.systemOf(props.at.systemId) || systems.value[0] || null);
    // 选中的项被删了：退到还在的那一层
    const path = computed(() => {
      const out = [];
      for (const id of system.value && system.value.id === props.at.systemId ? props.at.path : []) {
        if (!itemAt(system.value, [...out, id])) break;
        out.push(id);
      }
      return out;
    });
    const shown = computed(() => (system.value ? opened(system.value, path.value) : [])); // 列出来的；真选中的只有 path
    const columns = computed(() => {
      const s = system.value;
      const column = (_, depth) => ({ depth, items: columnOf(s, shown.value, depth), parent: depth ? itemAt(s, shown.value.slice(0, depth)) : null });
      return s ? s.layers.map(column).filter((c) => c.items) : [];
    });
    const full = computed(() => system.value.layers.length >= MAX_LAYERS);
    const go = (systemId, next = []) => emit("update:at", { systemId, path: next });
    function select(next, e) {
      unfold.value = { depth: next.length, from: e.currentTarget.offsetTop + e.currentTarget.offsetHeight / 2 };
      go(system.value.id, next);
    }
    const share = (depth) => attempt("system", () => actions.saveSystem(toggleShared(system.value, shown.value, depth)));
    const rename = (depth, name) => actions.saveSystem(renameLayer(system.value, depth, name));
    function dropLayer(depth) {
      const now = system.value;
      return askRemove({ ...ASK.layer, title: ASK.layer.title(now.layers[depth].name) }, refOf("layer", `${now.id}-${depth}`), () => actions.saveSystem(removeLayer(now, depth)));
    }

    // ---- 新建一套、一层、一项。填到一半去看别的，回到这一列还开着 ----
    const homeOf = (type, depth) => (type === "system" ? "" : [system.value.id, type === "layer" ? "" : [depth, ...path.value.slice(0, depth)].join("/")].join("@"));
    const adding = ref(null); // { type: "system" | "layer" | "item", depth }
    function resume() {
      const options = [{ type: "system" }, ...(system.value ? [{ type: "layer" }, ...columns.value.filter((c) => c.depth <= path.value.length).map((c) => ({ type: "item", depth: c.depth }))] : [])];
      adding.value = readonly.value ? null : options.find(({ type, depth }) => isKept(draftKey(type, homeOf(type, depth)))) || null;
    }
    watch(() => [system.value?.id, path.value.join("/")].join("/"), resume, { immediate: true });
    const spec = computed(() => {
      if (!adding.value) return null;
      const { type, depth } = adding.value;
      return newForm(type, { book: book.value, system: system.value, path: path.value, depth, home: homeOf(type, depth) });
    });
    const draftName = computed(() => (adding.value?.type === "item" ? peekDraft(spec.value.keep)?.fields.name || "" : null));
    // 在还没选到的那一列里新建：先选中它上面的，新项才有地方放
    async function addTo(depth) {
      if (path.value.length < depth) go(system.value.id, shown.value.slice(0, depth));
      await nextTick();
      adding.value = { type: "item", depth };
    }
    async function save(draft) {
      const { type, depth } = adding.value;
      const { item, body } = spec.value;
      const at = path.value;
      const next = { system: () => body(draft), layer: () => addLayer(system.value, draft.name, draft.shared), item: () => addItem(system.value, at, depth, item(draft)) }[type]();
      const saved = await actions.saveSystem(next);
      adding.value = null;
      if (type === "system") go(saved.id);
      if (type === "item") {
        const made = columnOf(saved, at, depth).find((x) => x.name === draft.name);
        if (made) go(saved.id, [...at.slice(0, depth), made.id]);
      }
      flash("", draft.name);
    }
    return { systems, system, path, shown, columns, full, adding, spec, draftName, unfold, readonly, go, select, share, rename, dropLayer, addTo, save, POWER, NAV };
  },
  template: `
    <div class="wp-ph"><span class="wp-title">{{ NAV.systems }}</span><span class="ui-pm">{{ POWER.meta(systems.length) }}</span><span class="ui-sp"></span>
      <button v-if="!readonly" type="button" class="ui-lk" @click="adding = { type: 'system' }">{{ POWER.addSystem }}</button></div>
    <div class="wp-about">{{ POWER.lead }}</div>
    <div class="wp-lb" data-scroll>
      <div v-if="systems.length" class="wp-sys">
        <button v-for="s in systems" :key="s.id" type="button" class="wp-sy" :class="{ 'wp-on': system && s.id === system.id }" @click="go(s.id)">
          <span class="wp-crest" aria-hidden="true">{{ s.name[0] }}</span>
          <span class="wp-symid"><span class="wp-a ui-one" :title="s.name">{{ s.name }}</span><span class="wp-b2">{{ POWER.sub(s.target, s.layers.length) }}</span></span></button>
      </div>
      <DraftForm v-if="adding && adding.type === 'system'" :spec="spec" :save="save" @cancel="adding = null" />
      <template v-if="system">
        <div v-if="system.text && path.length" class="wp-sysd"><RefText :text="system.text" /></div>
        <div class="wp-strip" data-scroll>
          <PowerColumn v-for="c in columns" :key="system.id + ':' + c.depth" :system="system" :depth="c.depth" :items="c.items" :path="path" :shown="shown" :parent="c.parent" :rename="rename"
                       :draft-name="adding && adding.depth === c.depth ? draftName : null" :unfold="unfold.depth === c.depth ? unfold.from : 0"
                       @select="select" @add="addTo" @share="share" @remove="dropLayer" />
          <div v-if="adding && adding.type === 'layer'" class="wp-col wp-coldraft"><DraftForm :key="spec.keep" :spec="spec" :save="save" @cancel="adding = null" /></div>
          <button v-else-if="!readonly" type="button" class="wp-ghost" :disabled="full" @click="adding = { type: 'layer' }">{{ full ? POWER.full : POWER.addLayer }}</button>
        </div>
        <DraftForm v-if="adding && adding.type === 'item'" :key="spec.keep" :spec="spec" :save="save" @cancel="adding = null" />
        <PowerDetail v-else :system="system" :path="path" @removed="go(system.id, path.slice(0, -1))" @system-removed="go('')" />
      </template>
      <div v-else-if="!adding" class="wp-empty"><b>{{ POWER.none }}</b><span>{{ POWER.noneText }}</span>
        <button v-if="!readonly" type="button" class="ui-b1" @click="adding = { type: 'system' }">{{ POWER.addSystem }}</button></div>
    </div>`,
};
