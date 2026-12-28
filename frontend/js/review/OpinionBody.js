import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { KindTag, SayBar } from "../ui/index.js";
import { REVIEW } from "./labels.js";

// 审出来的一条意见，除了标题、说明和按钮以外的几样：采纳以后怎样、采纳前要看的提醒、会影响哪几章、合好的一章、
// 写一句让 AI 改这一条。审核页签和聊天里的卡共用，同一件两边看到的一样。
// item 是待处理里的一件（格子见接线）；v-model 是打到一半的那句话；open 是输入条摆不摆出来。
export default {
  components: { KindTag, SayBar },
  props: {
    item: { type: Object, required: true },
    modelValue: { type: String, default: "" },
    open: Boolean,
    sending: Boolean,
    autofocus: Boolean,
    failure: { type: String, default: "" }, // 上一次没改成、没合成的原因
  },
  emits: ["update:modelValue", "submit", "go"],
  setup(props) {
    const folded = ref(false);
    // 不能撤的、会牵动别的章的，写在 warn 里，那里已经说了影响哪几章
    const affects = computed(() => (props.item.warn ? [] : props.item.affects || []));
    const kinds = computed(() => props.item.idea?.kinds || []);
    const onYes = computed(() => (props.item.idea ? props.item.options.find((o) => o.key === "yes")?.effect : ""));
    return { folded, affects, kinds, onYes, COMMON, REVIEW };
  },
  template: `
    <div class="rv-body">
      <p v-if="kinds.length" class="rv-kinds"><KindTag v-for="k in kinds" :key="k" :kind="k" /></p>
      <p v-if="item.idea?.effect" class="rv-line"><b>{{ REVIEW.effect }}</b>{{ item.idea.effect }}</p>
      <p v-if="onYes" class="rv-line"><b>{{ REVIEW.onYes }}</b>{{ onYes }}</p>
      <p v-if="affects.length" class="rv-line"><b>{{ REVIEW.affects }}</b><button v-for="c in affects" :key="c.chapter_id" type="button" class="rv-chapter" :title="c.title || null" @click="$emit('go', 'chapter:' + c.chapter_id)">{{ REVIEW.chapter(c.no) }}</button></p>
      <p v-if="item.warn" class="rv-warn" role="note"><b>{{ REVIEW.warn }}</b>{{ item.warn }}</p>
      <div v-if="item.idea?.merged" class="rv-merged">
        <button type="button" class="rv-merged__head" :aria-expanded="!folded" @click="folded = !folded"><span>{{ folded ? REVIEW.mergedSee : REVIEW.merged }}</span><small>{{ folded ? REVIEW.expand : COMMON.fold }}</small></button>
        <div v-if="!folded" class="rv-merged__text ui-serif" data-scroll tabindex="0"><h4>{{ item.idea.merged.title }}</h4><div>{{ item.idea.merged.body }}</div></div>
      </div>
      <p v-if="item.revised && !item.busy" class="rv-line"><span class="rv-tag">{{ REVIEW.revised }}</span></p>
      <p v-if="item.busy" class="rv-doing" role="status">{{ REVIEW.busy(item.busy) }}<i></i><i></i><i></i></p>
      <p v-else-if="failure || item.failed" class="rv-fail" role="alert">{{ failure || item.failed }}</p>
      <SayBar v-if="open && item.can_revise && !item.busy" :model-value="modelValue" :hint="REVIEW.sayHint" :label="REVIEW.sayLabel" :submit="REVIEW.saySubmit" :busy="sending" :autofocus="autofocus"
              @update:model-value="$emit('update:modelValue', $event)" @submit="$emit('submit')" />
    </div>`,
};
