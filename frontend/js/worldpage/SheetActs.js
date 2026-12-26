import { useWorld } from "./context.js";
import { NOTES, PAGE } from "./labels.js";

// 翻开一条设定、一个人物时最下面那一排：待确认的先给「确认」「忽略」，再是引用、修改、批注、删除。默认插槽放在删除前面。
export default {
  props: { target: { type: String, required: true }, pending: Boolean, revised: Boolean }, // target 是它的引用
  emits: ["edit", "note", "remove", "removed"],
  setup(props, { emit }) {
    const { decide, busyRef, quote } = useWorld();
    const ignore = async () => (await decide("reject", [props.target])) && !props.revised && emit("removed");
    return { decide, busyRef, quote, ignore, NOTES, PAGE };
  },
  template: `
    <div class="wp-oact">
      <template v-if="pending">
        <button type="button" class="ui-lk wp-gold" :disabled="busyRef" @click="decide('accept', [target])">{{ revised ? PAGE.useNew : PAGE.confirm }}</button>
        <button type="button" class="ui-lk ui-lk--gray" :disabled="busyRef" :title="revised ? PAGE.useOldTip : PAGE.dropTip" @click="ignore">{{ revised ? PAGE.useOld : PAGE.ignore }}</button><span class="wp-dv"></span></template>
      <button type="button" class="ui-lk ui-lk--gray" :title="PAGE.quoteTip" @click="quote(target)">{{ PAGE.quote }}</button>
      <button type="button" class="ui-lk ui-lk--gray" @click="$emit('edit')">{{ PAGE.edit }}</button>
      <button type="button" class="ui-lk ui-lk--gray" :title="NOTES.tip" @click="$emit('note')">{{ PAGE.note }}</button>
      <span class="ui-sp"></span><slot />
      <button type="button" class="ui-lk ui-lk--gray" @click="$emit('remove')">{{ PAGE.remove }}</button>
    </div>`,
};
