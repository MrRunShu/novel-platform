import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { Glyph, Reason } from "../ui/index.js";
import { ROW } from "./labels.js";
import Lines from "./Lines.js";
import { useRowAction, usePanel } from "./panelContext.js";

// 记录里除了说话和交代卡以外的几种一行：灰小字、做过的事、带一个去处的、已改、出错。

const rowProps = { row: { type: Object, required: true } };

// 读了什么、较早的内容已压缩……
export const HintRow = {
  props: rowProps,
  setup: () => ({ go: usePanel().go, COMMON }),
  template: `<div class="ch-hint">{{ row.text }}<button v-if="row.link" type="button" class="ch-x ch-x--go" @click="go(row.link)">{{ COMMON.see }}</button></div>`,
};

// 做过的一件事：答过的卡、开始和做完的活（✓ 同意了，空圈 没要）、已改（没有记号，有改前改后）。点开看当时的内容；还能撤的带 change_id。
export const DoneRow = {
  components: { Glyph, Lines },
  props: rowProps,
  setup(props) {
    const changed = props.row.kind === "change";
    const foldable = computed(() => !!(props.row.details?.length || props.row.diff?.length));
    const { go, rowAction } = usePanel();
    return { ...useRowAction(props), go, reask: () => rowAction(props.row, "reask"), open: ref(false), changed, foldable, COMMON, ROW };
  },
  template: `
    <div :class="[changed ? 'ch-cg' : 'ch-n', { 'ch-cg--undone': changed && row.undone }]">
      <i v-if="!changed" class="ch-mk" :class="'ch-mk--' + row.mark" aria-hidden="true"></i>
      <component :is="foldable ? 'button' : 'div'" :type="foldable ? 'button' : null" class="ch-n__main" :aria-expanded="foldable ? open : null" @click="foldable && (open = !open)">
        <span class="ch-n__text ui-one" :title="row.text">{{ row.text }}</span>
        <template v-if="row.answer"><span class="ch-n__arrow">→</span><span class="ch-n__answer ui-one" :title="row.answer">{{ row.answer }}</span></template>
        <Glyph v-if="foldable" name="down" class="ch-cv" :class="{ 'ch-cv--up': open }" />
      </component>
      <button v-if="row.link && !(changed && row.undone)" type="button" class="ch-x" :class="{ 'ch-x--go': !changed }" @click="go(row.link)">{{ COMMON.see }}</button>
      <button v-if="row.reask" type="button" class="ch-x" :title="ROW.reaskTip" @click="reask">{{ ROW.reask }}</button>
      <span v-if="row.undone" class="ch-was">{{ ROW.undone }}</span>
      <button v-else-if="row.change_id" type="button" class="ch-x" :disabled="busy" @click="run('undo')">{{ busy ? COMMON.busy : COMMON.undo }}</button>
    </div>
    <div v-if="open" class="ch-detail" :class="{ 'ch-detail--change': changed }"><Lines :rows="row.details" :diff="row.diff" /></div>
    <div v-if="error" class="ch-fail" role="alert">{{ error }}</div>`,
};

// 「停在第 5 步 · 接着推 ›」「查出 3 个问题 · 查看 ›」：有 link 就去看，没有就做这一行自己的事
export const PointerRow = {
  props: rowProps,
  setup(props) {
    const { busy, error, run } = useRowAction(props);
    const { go } = usePanel();
    const act = () => (props.row.link ? go(props.row.link) : run("go"));
    return { busy, error, act };
  },
  template: `
    <div class="ch-n">
      <i class="ch-mk" :class="'ch-mk--' + (row.mark || 'dot')" aria-hidden="true"></i>
      <span class="ch-n__lead">{{ row.text }}</span><span class="ch-n__sep">·</span>
      <button type="button" class="ch-x ch-x--go" :disabled="busy" @click="act">{{ row.action }}</button>
    </div>
    <div v-if="error" class="ch-fail" role="alert">{{ error }}</div>`,
};

// 这一次回复出错。活儿出错（推演、写章）是等人动手的事，走输入框上面那张卡
export const ErrorRow = {
  components: { Reason },
  props: rowProps,
  setup: (props) => ({ ...useRowAction(props), COMMON }),
  template: `
    <div class="ch-err" role="alert"><span class="ch-err__text"><Reason :text="row.text" /></span>
      <button v-if="row.retry" type="button" class="ch-x" :disabled="busy" @click="run('retry')">{{ busy ? COMMON.busy : COMMON.retry }}</button></div>
    <div v-if="error" class="ch-fail" role="alert">{{ error }}</div>`,
};
