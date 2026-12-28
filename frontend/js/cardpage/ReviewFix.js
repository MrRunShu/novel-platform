import { watch } from "vue";
import { useTask } from "../ui/index.js";
import { REVIEW } from "../review/labels.js";

// AI 改过的一处：改前、改后、为什么，能换回来。后来又改过的换不回来，不放按钮
export default {
  props: { fix: { type: Object, required: true }, back: { type: Function, required: true }, doing: { type: String, default: "" } },
  emits: ["go"],
  setup(props) {
    const { busy, error, run, clear } = useTask();
    watch(() => props.doing, clear); // 「等它写完」的红字，写完就不用留着
    return { busy, error, putBack: () => run(props.back), REVIEW };
  },
  template: `
    <div class="rv-fix" :class="{ 'rv-fix--back': fix.state !== 'now' }" :data-fix="fix.state">
      <div class="rv-fix__head"><button type="button" class="cp-lk" @click="$emit('go', 'chapter:' + fix.chapter_id)">{{ REVIEW.chapter(fix.no) }}</button><span class="ui-sp"></span>
        <button v-if="fix.state === 'now'" type="button" class="cp-tb" :disabled="busy || !!doing" :title="doing ? REVIEW.hold(doing) : null" @click="putBack">{{ REVIEW.back }}</button>
        <span v-else class="cp-sub">{{ fix.state === 'back' ? REVIEW.isBack : REVIEW.changed }}</span></div>
      <dl class="rv-ba"><dt>{{ REVIEW.before }}</dt><dd class="ui-serif">{{ fix.before }}</dd><dt>{{ REVIEW.after }}</dt><dd class="ui-serif">{{ fix.after || REVIEW.cut }}</dd><dt>{{ REVIEW.why }}</dt><dd>{{ fix.why }}</dd></dl>
      <p v-if="error" class="cp-it__error" role="alert">{{ error }}</p>
    </div>`,
};
