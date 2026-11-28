import { computed, ref } from "vue";
import ConfirmDialog from "../ConfirmDialog.js";
import PopMenu from "../PopMenu.js";
import { canToggleShared } from "../../abilities/abilityTree.js";
import { ABILITIES } from "../../labels.js";

// 路径条：圆点串在一条细线上，每一层一个圆点——走过的实心中绿，当前这一层深绿加光晕，没走到的空心；
// 圆点下面是层名和选中那一项的名字；最右一个虚线小圆"加一层"。第 1 层以后的层名右边有"⋯"：改名、共用、删掉这一层。
export default {
  components: { ConfirmDialog, PopMenu },
  props: {
    system: { type: Object, required: true },
    values: { type: Array, required: true }, // 每一层选中的项名（没选的缺着）
    level: { type: Number, required: true }, // 现在看的是第几层
    canAdd: Boolean,
  },
  emits: ["go", "add-layer", "rename-layer", "toggle-shared", "drop-layer"],
  setup(props, { emit }) {
    const P = ABILITIES.path;
    const segs = computed(() => [
      { level: 0, label: ABILITIES.system.title },
      ...props.system.layers.map((l, i) => ({ level: i + 1, label: l.name, shared: l.shared })),
    ]);
    const dialog = ref(null); // {kind: "rename" | "drop", depth, name}
    const draft = ref("");
    const rename = (depth, name, close) => {
      close();
      draft.value = name;
      dialog.value = { kind: "rename", depth, name };
    };
    const drop = (depth, name, close) => {
      close();
      dialog.value = { kind: "drop", depth, name };
    };
    function confirm() {
      const { kind, depth } = dialog.value;
      dialog.value = null;
      if (kind === "rename") draft.value.trim() && emit("rename-layer", depth, draft.value.trim());
      else emit("drop-layer", depth);
    }
    const dotClass = (s) => (s.level === props.level ? "abil-seg__dot--now" : s.level < props.level ? "abil-seg__dot--done" : "");
    const shareable = (s) => canToggleShared(props.system, s.level - 1);
    return { P, segs, dialog, draft, rename, drop, confirm, dotClass, shareable };
  },
  template: `
    <nav class="abil-path" :aria-label="P.addLayer">
      <div v-for="(s, i) in segs" :key="s.level" class="abil-seg" :class="{ 'abil-seg--line': i < segs.length - 1 || canAdd, 'abil-seg--past': s.level < level }">
        <button type="button" class="abil-seg__btn" :aria-current="s.level === level ? 'step' : null" :title="s.label" @click="$emit('go', s.level)">
          <span class="abil-seg__dot" :class="dotClass(s)"></span>
          <span class="abil-seg__label" :class="{ 'abil-seg__label--now': s.level === level }">{{ s.label }}</span>
          <span class="abil-seg__val" :class="{ 'abil-seg__val--now': s.level === level, 'abil-seg__val--none': !values[s.level] }">{{ values[s.level] || '—' }}</span>
        </button>
        <PopMenu v-if="s.level > 0" class="abil-seg__more" :width="184" down align="right" menu>
          <template #trigger="{ toggle, open }">
            <button type="button" class="abil-seg__dots" :aria-expanded="open" aria-haspopup="menu" :aria-label="P.menuAria(s.label)" @click="toggle">⋯</button>
          </template>
          <template #default="{ close }">
            <button type="button" role="menuitem" class="pop__item" @click="rename(s.level - 1, s.label, close)">{{ P.rename }}</button>
            <button type="button" role="menuitem" class="pop__item" :disabled="!shareable(s)" :title="shareable(s) ? '' : P.shareBusy"
                    @click="close(); $emit('toggle-shared', s.level - 1)">{{ s.shared ? P.unshare : P.share }}</button>
            <button type="button" role="menuitem" class="pop__item pop__item--delete" @click="drop(s.level - 1, s.label, close)">{{ P.drop }}</button>
          </template>
        </PopMenu>
      </div>
      <div v-if="canAdd" class="abil-seg abil-seg--add">
        <button type="button" class="abil-seg__btn abil-seg__btn--add" :title="P.addLayerTip" @click="$emit('add-layer')">
          <span class="abil-seg__dot abil-seg__dot--add">+</span>
          <span class="abil-seg__label">{{ P.addLayer }}</span>
        </button>
      </div>
      <ConfirmDialog v-if="dialog?.kind === 'rename'" :title="P.renameTitle" confirm-label="好" @confirm="confirm" @cancel="dialog = null">
        <input v-model="draft" type="text" class="abil-dialog-input" maxlength="20" :placeholder="P.renameHolder" :aria-label="P.renameTitle" autofocus>
      </ConfirmDialog>
      <ConfirmDialog v-if="dialog?.kind === 'drop'" :title="P.dropTitle(dialog.name)" :message="P.dropBody" :confirm-label="P.dropOk" warm @confirm="confirm" @cancel="dialog = null" />
    </nav>`,
};
