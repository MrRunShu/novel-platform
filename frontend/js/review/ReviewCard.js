import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { usePanel } from "../chatpanel/panelContext.js";
import { SkillsUsed, useTask } from "../ui/index.js";
import { REVIEW } from "./labels.js";
import { skippedIn } from "./model.js";

// 聊天记录里「审完了」的那一条：改好几处、几件等他定，现在看，还是先放着。
// 只有说的就是眼前这张卡、最近一次、他还没拿主意、下面也没有别的卡等着他时才摊开；别的时候是一行，写着还剩几件，不跟正填着的卡抢。
export default {
  components: { SkillsUsed },
  props: { row: { type: Object, required: true } },
  setup(props) {
    const { review } = usePanel();
    const { busy, error, run } = useTask();
    const { id, fixed, waiting = 0, tips = 0 } = props.row.review; // 一章都没看成的没有这三样数
    const left = computed(() => review.value.left(id) || { todo: waiting, tips });
    const none = computed(() => !left.value.todo && !left.value.tips);
    const settled = computed(() => none.value && waiting + tips > 0); // 原来有，在别处都定完了
    const about = computed(() => review.value.about(props.row)); // 别的卡的：写上是哪张
    const title = computed(() => about.value + props.row.title);
    const line = computed(() => [title.value, rest.value].filter(Boolean).join(" · "));
    const skipped = skippedIn(props.row.review);
    const open = computed(() => !about.value && review.value.latest === id && !review.value.chosen(id) && !review.value.crowded && !settled.value);
    const rest = computed(() => {
      const { todo, tips: some } = left.value;
      if (todo) return review.value.chosen(id) === "later" ? REVIEW.putOff(todo) : REVIEW.waiting(todo);
      if (some) return REVIEW.tipsLeft(some);
      return fixed === undefined ? "" : REVIEW.allDone;
    });
    const look = () => run(() => review.value.look(props.row));
    const see = () => run(() => review.value.see(props.row));
    const later = () => review.value.later(id);
    return { line, skipped, busy, error, left, none, open, look, see, later, COMMON, REVIEW };
  },
  template: `
    <div v-if="open" class="ch-rp rv-done">
      <i class="ch-mk ch-mk--ai" aria-hidden="true"></i>
      <b class="rv-done__title">{{ row.title }}</b>
      <div class="ch-rp__body rv-done__body">{{ row.body }}<div v-if="skipped">{{ skipped }}</div></div>
      <SkillsUsed :names="row.review.skills || []" />
      <div class="rv-done__acts"><span v-if="left.todo" class="rv-done__note">{{ REVIEW.noHurry }}</span><span class="ui-sp"></span>
        <button v-if="none" type="button" class="ui-b2" @click="later">{{ REVIEW.ok }}</button>
        <template v-else><button type="button" class="ui-b2" :disabled="busy" @click="later">{{ REVIEW.later }}</button><button type="button" class="ui-b1" :disabled="busy" @click="look">{{ REVIEW.lookNow }}</button></template></div>
    </div>
    <div v-else class="ch-n"><i class="ch-mk ch-mk--ai" aria-hidden="true"></i>
      <span class="ch-n__text ui-one" :title="line">{{ line }}</span><span class="ui-sp"></span>
      <button type="button" class="ch-x ch-x--go" :disabled="busy" @click="see">{{ COMMON.see }}</button></div>
    <div v-if="error" class="ch-fail" role="alert">{{ error }}</div>`,
};
