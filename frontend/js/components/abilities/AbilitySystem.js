import { computed, ref, watch } from "vue";
import AbilityDetail from "./AbilityDetail.js";
import AbilityEmpty from "./AbilityEmpty.js";
import AbilityLevel from "./AbilityLevel.js";
import AbilityModule from "./AbilityModule.js";
import AbilityPath from "./AbilityPath.js";
import AbilitySplit from "./AbilitySplit.js";
import AbilitySummary from "./AbilitySummary.js";
import ConfirmDialog from "../ConfirmDialog.js";
import { errorText } from "../../api.js";
import {
  MAX_LAYERS, addLayer, addNodes, chainTail, countItems, listAt, moveNode, nodeAt, removeLayer, removeNode, reorderNode, resolve, toggleShared, unchainTail,
} from "../../abilities/abilityTree.js";
import { snippet } from "../../format.js";
import { ABILITIES } from "../../labels.js";
import { setQuote } from "../../stores/chat.js";

// 力量体系这一块（大框里的内容）：路径条 + 当前层的列表 + 选中项的小结（或展开页）。
// 状态只有三样：sel（点过的各层的项）、viewLevel（现在看第几层）、expanded（是不是展开页）；其余都从文档算出来。
// 第 0 层是体系自己的一列，第 1 层起是体系的各层；每个改动都是"在最新一份上套用改法再整体保存"。
export default {
  components: { AbilityDetail, AbilityEmpty, AbilityLevel, AbilityModule, AbilityPath, AbilitySplit, AbilitySummary, ConfirmDialog },
  props: {
    doc: { type: Object, required: true }, // 整份能力与规则
    update: { type: Function, required: true }, // (改法) => Promise，见 abilitiesSession
    target: { type: String, required: true }, // 引用时带给聊天的 ref
    ask: { type: Function, required: true }, // (话) 把"让 AI 搭／写"的请求发进聊天
    on: { type: Boolean, default: true }, // 大框开着还是折叠成一行
    focus: { type: Object, default: null }, // {path}：要切到并圈出的那一级（各层项的 id，第 0 个是体系）
  },
  emits: ["toggle"],
  setup(props) {
    const L = ABILITIES;
    const sel = ref([]);
    const viewLevel = ref(0);
    const expanded = ref(false);
    const splitFor = ref(null); // {at, ids, name}
    const flashId = ref("");
    const chained = ref(null); // {up, at, count, text}：刚粘贴多行连成一串
    const dropAsk = ref(null);
    const error = ref("");
    const ringId = ref(""); // 从别处跳过来要圈出的那一项

    watch(
      () => props.focus,
      (f) => {
        if (!f) return;
        sel.value = f.path.slice();
        viewLevel.value = f.path.length - 1;
        expanded.value = false;
        splitFor.value = null;
        chained.value = null;
        ringId.value = f.path.at(-1);
      },
      { immediate: true },
    );

    const ids = computed(() => resolve(props.doc, sel.value, viewLevel.value));
    const system = computed(() => props.doc.systems.find((s) => s.id === ids.value[0]) ?? null);
    const level = computed(() => Math.min(viewLevel.value, ids.value.length, system.value?.layers.length ?? 0));
    const list = computed(() => listAt(props.doc, ids.value, level.value) ?? []);
    const node = computed(() => list.value.find((n) => n.id === ids.value[level.value]) ?? null);
    const layerName = computed(() => (level.value === 0 ? L.system.title : system.value.layers[level.value - 1].name));
    const big = computed(() => expanded.value && !!node.value);

    const rows = computed(() =>
      list.value.map((n) => {
        const owner = level.value === 0 ? n : system.value;
        const below = owner.layers[level.value];
        return {
          id: n.id,
          name: n.name,
          filled: !!n.text.trim(),
          ranged: !!n.range,
          enter: !!below && !n.range,
          split: !below && !n.range && owner.layers.length < MAX_LAYERS,
        };
      }),
    );
    const values = computed(() => ids.value.map((_, l) => nodeAt(props.doc, ids.value, l)?.name ?? ""));
    const note = computed(() => {
      const s = system.value;
      if (!s) return "";
      return s.layers.length ? L.system.stat(s.name, s.layers.length, countItems(s)) : L.system.statNoLayer(s.name, countItems(s));
    });
    const canAdd = computed(() => {
      const s = system.value;
      if (!s || s.layers.length >= MAX_LAYERS) return false;
      const deepest = nodeAt(props.doc, ids.value, s.layers.length);
      return !!deepest && !deepest.range;
    });
    const tags = computed(() => {
      const n = node.value;
      if (!n) return [];
      const out = [];
      const pre = n.predecessor && list.value.find((x) => x.id === n.predecessor.item_id);
      if (pre) out.push(L.summary.from(pre.name) + (n.predecessor.note ? `（${n.predecessor.note}）` : ""));
      if (n.range) out.push(L.summary.range(n.range.start, n.range.end, n.range.unit));
      if (level.value === 0 && n.applies_to) out.push(L.summary.target(n.applies_to));
      return out;
    });
    const siblings = computed(() => (level.value === 0 ? [] : list.value.filter((n) => n.id !== node.value?.id).map((n) => ({ id: n.id, name: n.name }))));
    const empty = computed(() => {
      const at = level.value;
      if (at === 0) return { title: L.empty.system, holder: L.empty.holder.system, examples: L.empty.examples };
      const parent = nodeAt(props.doc, ids.value, at - 1)?.name ?? "";
      const name = system.value.layers[at - 1].name;
      return { title: L.empty.layer(parent, name), holder: L.empty.holder.layer(name), examples: [] };
    });
    const splitting = computed(() => {
      const f = splitFor.value;
      if (!f) return null;
      const owner = props.doc.systems.find((s) => s.id === f.ids[0]);
      const upper = f.at >= 1 ? owner?.layers[f.at - 1] : null;
      return { name: f.name, upperName: upper?.name ?? "", upperShared: !!upper?.shared };
    });

    // 改动：失败时把原因放在块上面，不吞
    async function run(change) {
      error.value = "";
      try {
        return await props.update(change);
      } catch (e) {
        error.value = errorText(e);
        return null;
      }
    }
    const above = () => ids.value.slice(0, level.value);
    const flash = (id) => {
      flashId.value = id;
      setTimeout(() => flashId.value === id && (flashId.value = ""), 900);
    };
    const quoteText = (n) => `${L.system.title} · ${layerName.value} · ${n.name}${n.text.trim() ? `：${snippet(n.text)}` : ""}`;

    // ---- 走路 ----
    function select(id) {
      ringId.value = "";
      const at = level.value;
      sel.value = [...ids.value.slice(0, at), id];
      viewLevel.value = at;
    }
    function enter(id) {
      ringId.value = "";
      const at = level.value;
      sel.value = [...ids.value.slice(0, at), id];
      viewLevel.value = at + 1;
      chained.value = null;
    }
    function open(id) {
      select(id);
      expanded.value = true;
    }
    function go(l) {
      ringId.value = "";
      sel.value = ids.value.slice();
      viewLevel.value = l;
      expanded.value = false;
      chained.value = null;
    }

    // ---- 增删移 ----
    async function add(names) {
      const at = level.value;
      const up = above();
      const saved = await run((d) => addNodes(d, up, at, names));
      if (!saved) return;
      sel.value = [...up, listAt(saved, up, at).slice(-names.length)[0].id];
      viewLevel.value = at;
      chained.value = null;
      // 一次加了好几项：默认连成一级比一级高，前身要保存过才有 id，所以是第二次保存
      if (at > 0 && names.length > 1 && (await run((d) => chainTail(d, up, at, names.length)))) {
        chained.value = { up, at, count: names.length, text: L.list.chained(names) };
      }
    }
    async function unchain() {
      const { up, at, count } = chained.value;
      chained.value = null;
      await run((d) => unchainTail(d, up, at, count));
    }
    async function move(id, delta) {
      const at = level.value;
      const up = above();
      if (await run((d) => moveNode(listAt(d, up, at), id, delta))) flash(id);
    }
    async function reorder(from, to) {
      const at = level.value;
      const up = above();
      if (await run((d) => reorderNode(listAt(d, up, at), from, to))) flash(from);
    }
    const hasContent = (n) => !!(n.text?.trim() || n.children?.length || n.items?.length || n.layers?.length);
    function askDrop(id) {
      const n = list.value.find((x) => x.id === id);
      if (hasContent(n)) dropAsk.value = { id, name: n.name };
      else doDrop(id);
    }
    async function doDrop(id) {
      const at = level.value;
      const up = above();
      dropAsk.value = null;
      if (await run((d) => removeNode(d, up, at, id))) {
        sel.value = up;
        expanded.value = false;
      }
    }

    // ---- 改一项 ----
    const patchNode = (patch) => {
      const at = level.value;
      const target = ids.value.slice(0, at + 1);
      return props.update((d) => Object.assign(nodeAt(d, target, at), patch)); // 抛错交给展开页显示
    };
    const rename = (name) => patchNode({ name });

    // ---- 往下分 ----
    function openSplit(at, target) {
      splitFor.value = { at, ids: target, name: nodeAt(props.doc, target, at).name };
      error.value = "";
    }
    const splitRow = (id) => openSplit(level.value, [...ids.value.slice(0, level.value), id]);
    const splitBar = () => openSplit(system.value.layers.length, ids.value.slice(0, system.value.layers.length + 1));
    async function confirmSplit({ name, shared }) {
      const { at, ids: target } = splitFor.value;
      if (!(await run((d) => addLayer(d.systems.find((s) => s.id === target[0]), name, shared)))) return;
      sel.value = target;
      viewLevel.value = at + 1;
      splitFor.value = null;
      expanded.value = false;
      chained.value = null;
    }

    // ---- 层 ----
    const layerOp = (change) => run((d) => change(d.systems.find((s) => s.id === ids.value[0])));
    const renameLayer = (depth, name) => layerOp((s) => (s.layers[depth].name = name));
    const shareLayer = (depth) => layerOp((s) => toggleShared(s, depth));
    async function dropLayer(depth) {
      const keep = ids.value.slice(0, depth + 1);
      if (!(await layerOp((s) => removeLayer(s, depth)))) return;
      sel.value = keep;
      viewLevel.value = Math.min(viewLevel.value, depth);
      expanded.value = false;
    }

    const quote = () => setQuote({ ref: props.target, text: quoteText(node.value) });
    const askAi = (text) => props.ask(text);

    return {
      L, ids, system, level, list, node, layerName, big, rows, values, note, canAdd, tags, siblings, empty, splitting, sel, expanded, flashId, ringId, chained, dropAsk, error,
      select, enter, open, go, add, unchain, move, reorder, askDrop, doDrop, rename, patchNode, splitRow, splitBar, confirmSplit, renameLayer, shareLayer, dropLayer, quote, askAi,
      cancelSplit: () => (splitFor.value = null),
      closeBig: () => (expanded.value = false),
    };
  },
  template: `
    <AbilityModule :title="L.system.title" :note="note" :on="on" :switch-aria="L.system.switchAria" @toggle="$emit('toggle')">
    <div class="abil-sys">
      <AbilityPath v-if="system" :system="system" :values="values" :level="level" :can-add="canAdd" @go="go" @add-layer="splitBar"
                   @rename-layer="renameLayer" @toggle-shared="shareLayer" @drop-layer="dropLayer" />
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <div v-if="chained" class="abil-note">
        <span>{{ chained.text }}</span>
        <button type="button" class="abil-note__btn" @click="unchain">{{ L.list.unchain }}</button>
        <button type="button" class="abil-note__x" :aria-label="L.list.gotIt" @click="chained = null">×</button>
      </div>
      <div class="abil-stage">
        <AbilitySplit v-if="splitting" :parent-name="splitting.name" :upper-name="splitting.upperName" :upper-shared="splitting.upperShared"
                      @ok="confirmSplit" @cancel="cancelSplit" />
        <AbilityEmpty v-else-if="!list.length" :key="level + ':' + (ids[0] || '')" :title="empty.title" :holder="empty.holder" :examples="empty.examples"
                      @add="add" @ask-ai="askAi(level === 0 ? L.aiAsk.system : L.aiAsk.layer(values[level - 1], layerName))" />
        <div v-else class="abil-block" :class="{ 'abil-block--big': big }">
          <AbilityDetail v-if="big" :key="node.id" :node="node" :layer-name="layerName" :is-system="level === 0" :siblings="siblings" :tags="tags"
                         :save="patchNode" :rename="rename" @close="closeBig" @quote="quote" @ask-ai="askAi(L.aiAsk.item(node.name))" @drop="askDrop(node.id)" />
          <template v-else>
            <AbilityLevel :rows="rows" :selected-id="node?.id ?? ''" :flash-id="flashId" :ring-id="ringId" :layer-name="layerName"
                          @select="select" @open="open" @enter="enter" @split="splitRow" @move="move" @drop="askDrop" @reorder="reorder" @add="add" />
            <AbilitySummary v-if="node" :layer-name="layerName" :name="node.name" :text="node.text" :tags="tags" @open="expanded = true" @quote="quote"
                            @ask-ai="askAi(L.aiAsk.item(node.name))" />
          </template>
        </div>
      </div>
      <ConfirmDialog v-if="dropAsk" :title="L.list.dropTitle(dropAsk.name)" :message="L.list.dropBody" :confirm-label="L.list.dropOk" warm
                     @confirm="doDrop(dropAsk.id)" @cancel="dropAsk = null" />
    </div>
    </AbilityModule>`,
};
