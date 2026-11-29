import { nextTick, ref, watch } from "vue";
import { ABILITIES } from "../../labels.js";

// 当前这一层：固定 400×480 的淡灰框，一行一项（行首圆点＝写过说明，只写名字）。项多了框里滚动。
// 单击选中、双击展开；↑ ↓ × 只在选中的那一行、鼠标停在框里时出现；整行可拖动排序。
// rows: [{id, name, filled, enter, split, ranged}]，哪些能进下一层、能往下分由上面算好。
export default {
  props: {
    rows: { type: Array, required: true },
    selectedId: { type: String, default: "" },
    flashId: { type: String, default: "" },
    ringId: { type: String, default: "" }, // 从别处跳过来要圈出的那一项
    layerName: { type: String, required: true },
  },
  emits: ["select", "open", "enter", "split", "move", "drop", "reorder", "add"],
  setup(props, { emit }) {
    const L = ABILITIES.list;
    const adding = ref(false);
    const draft = ref("");
    const input = ref(null);
    const dragId = ref("");
    const root = ref(null);
    // 圈出的那一行可能在框里滚动区的下面，滚到看得见
    watch(
      () => props.ringId,
      async (id) => {
        if (!id) return;
        await nextTick();
        root.value?.querySelector(`[data-id="${id}"]`)?.scrollIntoView({ block: "nearest" });
      },
      { immediate: true },
    );
    async function startAdd() {
      draft.value = "";
      adding.value = true;
      await nextTick();
      input.value?.focus();
    }
    function commitAdd() {
      if (!adding.value) return;
      adding.value = false;
      const name = draft.value.trim();
      if (name) emit("add", [name]);
    }
    const drop = (toId) => {
      if (dragId.value) emit("reorder", dragId.value, toId);
      dragId.value = "";
    };
    return { L, adding, draft, input, dragId, root, startAdd, commitAdd, drop };
  },
  template: `
    <div ref="root" class="abil-list" role="list" :aria-label="L.aria(layerName)">
      <div class="abil-list__grid">
        <div v-for="r in rows" :key="r.id" class="abil-row" :class="{ 'abil-row--on': r.id === selectedId, 'abil-row--flash': r.id === flashId, 'abil-row--ring': r.id === ringId, 'abil-row--drag': r.id === dragId }"
             role="listitem" :data-id="r.id" tabindex="0" draggable="true" :aria-current="r.id === selectedId" :title="L.rowTip"
             @click="$emit('select', r.id)" @dblclick="$emit('open', r.id)" @keydown.enter.self="$emit('open', r.id)"
             @dragstart="dragId = r.id" @dragover.prevent @drop.prevent="drop(r.id)" @dragend="dragId = ''">
          <span class="abil-row__dot" :class="{ 'abil-row__dot--filled': r.filled }" aria-hidden="true"></span>
          <span class="abil-row__name">{{ r.name }}</span>
          <span class="abil-row__cell">
            <span class="abil-row__acts">
              <button type="button" :aria-label="L.up" :title="L.up" @click.stop="$emit('move', r.id, -1)">↑</button>
              <button type="button" :aria-label="L.down" :title="L.down" @click.stop="$emit('move', r.id, 1)">↓</button>
              <button type="button" class="abil-row__del" :aria-label="L.drop" :title="L.drop" @click.stop="$emit('drop', r.id)">×</button>
            </span>
            <button v-if="r.enter" type="button" class="abil-row__enter" :aria-label="L.enter" :title="L.enter" @click.stop="$emit('enter', r.id)">›</button>
            <button v-if="r.split" type="button" class="abil-row__split" :title="L.splitTip" @click.stop="$emit('split', r.id)">{{ L.split }}</button>
            <span v-if="r.ranged" class="abil-row__numbered" :title="L.numberedTip">{{ L.numbered }}</span>
          </span>
        </div>
        <div v-if="adding" class="abil-row abil-row--new">
          <span class="abil-row__dot" aria-hidden="true"></span>
          <input ref="input" v-model="draft" type="text" class="abil-row__input" maxlength="60" :aria-label="L.addAria"
                 @keydown.enter.prevent="commitAdd" @keydown.esc.stop="adding = false" @blur="commitAdd">
        </div>
        <button v-else type="button" class="abil-list__add" @click="startAdd">{{ L.add }}</button>
      </div>
    </div>`,
};
