import { refOf } from "../ui/index.js";
import { useWorld } from "./context.js";
import { PAGE } from "./labels.js";

// AI 在人物身上提的一项能力、资源、状态，就在它旁边「留下」「删除」，不用点进抽屉。proposal 是等他点头的那一次变化。
export default {
  props: { proposal: { type: Object, required: true } },
  setup(props) {
    const { decide, readonly, busyRef } = useWorld();
    return { judge: (verb) => decide(verb, [refOf("change", props.proposal.id)]), readonly, busyRef, PAGE };
  },
  template: `
    <div v-if="!readonly" class="wp-itd">
      <button type="button" class="ui-lk ui-lk--s wp-gold" :disabled="busyRef" @click.stop="judge('accept')">{{ PAGE.keep }}</button>
      <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busyRef" @click.stop="judge('reject')">{{ PAGE.remove }}</button></div>`,
};
