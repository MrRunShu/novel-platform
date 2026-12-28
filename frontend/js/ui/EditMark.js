import { computed } from "vue";
import { EDITS } from "../labels/base.js";
import EditDots from "./EditDots.js";

// 等他定的卡上、输入框上的小标记：下一句话要带上几处改动。没有要带的就不画，点了打开清单。say 是怎么说这几处。
// told：没有未读的时候，改写「已带上 N 处」（读之前就摆着的那张卡用）。edits 见 book/useEdits.js
export default {
  components: { EditDots },
  props: { edits: { type: Object, required: true }, say: { type: Function, required: true }, told: Boolean },
  emits: ["open"],
  setup(props) {
    const now = computed(() => {
      const { unread, items, last } = props.edits;
      if (unread) return { count: unread, items: items.filter((x) => x.state === "unread"), text: props.say(EDITS.count(unread)) };
      return props.told && last.length ? { count: last.length, items: last, text: EDITS.carried(EDITS.count(last.length)) } : null;
    });
    return { now, EDITS };
  },
  template: `
    <button v-if="now" type="button" class="ui-mark" :title="EDITS.open" @click="$emit('open', $event)"><EditDots :items="now.items" :count="now.count" :news="edits.news" small /><span>{{ now.text }}</span></button>`,
};
