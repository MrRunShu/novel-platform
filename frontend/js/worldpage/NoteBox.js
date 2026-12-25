import { useDraft } from "../ui/index.js";
import { useWorld } from "./context.js";
import { NOTES, PAGE } from "./labels.js";
import RefInput from "./RefInput.js";
import RefText from "./RefText.js";

// 批注：写给 AI 的一句意见，先攒着。外面点「批注」就调 open() 出文字框；没添加的字留着。
export default {
  components: { RefInput, RefText },
  props: { target: { type: String, required: true }, notes: { type: Array, default: () => [] } },
  setup(props) {
    const { actions } = useWorld();
    const { draft, open, save, drop } = useDraft(() => props.target + "/note", () => "");
    const { target } = props;
    const add = () => draft.value.now.trim() && save((text) => actions.addNote(target, text.trim()));
    return { draft, open, drop, add, NOTES, PAGE };
  },
  template: `
    <div v-if="notes.length" class="wp-ol"><span class="wp-l">{{ PAGE.note }}</span><div class="wp-notes">
      <div v-for="n in notes" :key="n.id" class="wp-notei"><span class="wp-grow"><RefText :text="n.text" /></span><span class="wp-wait">{{ NOTES.waiting }}</span></div></div></div>
    <template v-if="draft">
      <div class="wp-erow"><RefInput v-model="draft.now" :label="PAGE.note" :placeholder="NOTES.tip" :disabled="draft.busy" @enter="add" />
        <button type="button" class="ui-b2" :disabled="draft.busy" @click="drop">{{ PAGE.cancel }}</button>
        <button type="button" class="ui-b1" :disabled="draft.busy || !draft.now.trim()" @click="add">{{ draft.busy ? PAGE.saving : NOTES.add }}</button></div>
      <span v-if="draft.error" class="fm-warn" role="alert">{{ draft.error }}</span>
    </template>`,
};
