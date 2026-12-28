import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SayBar, useDraft } from "../ui/index.js";
import { IDEA, WRITTEN } from "./labels.js";
import { usePanel } from "./panelContext.js";

// 写好了的一章：写完查过哪几样（没有问题也写，没查成写没查成）、自己改过的几处看改前改后，下面直接写修改意见。
// chapter 是后端的 written：{ chapter_id, no, title, checks: [{ what, found, left, failed }], fixes: [{ index, before, after, why }] }
export default {
  components: { SayBar },
  props: { chapter: { type: Object, required: true }, unfolded: Boolean, named: Boolean }, // 一次写了几章时：named 写上是哪一章，unfolded 是先摊开的那一章
  setup(props) {
    const { go, opinion } = usePanel();
    const open = ref(props.unfolded || !props.named);
    const showFixes = ref(false);
    const { draft, save } = useDraft(() => `chapter:${props.chapter.chapter_id}/opinion`, () => "", { always: true, saved: true });
    const rows = computed(() => props.chapter.checks.map((x) => ({ ...x, said: x.failed ? WRITTEN.failed : !x.found ? WRITTEN.fine : x.left ? WRITTEN.left(x.found, x.left) : WRITTEN.fixed(x.found) })));
    const send = () => save((text) => opinion(props.chapter.chapter_id, text.trim()));
    return { open, showFixes, draft, rows, send, go, COMMON, IDEA, WRITTEN };
  },
  template: `
    <div class="ch-wrote" :data-chapter="chapter.chapter_id">
      <button v-if="named" type="button" class="ch-wrote__name" :aria-expanded="open" @click="open = !open">{{ WRITTEN.name(chapter) }}<span>{{ open ? COMMON.fold : WRITTEN.unfold }}</span></button>
      <template v-if="open">
        <div class="ch-checks"><div class="ch-checks__top"><span>{{ rows.length ? WRITTEN.checked : WRITTEN.unchecked }}</span><button type="button" class="ch-x ch-x--go" @click="go('chapter:' + chapter.chapter_id)">{{ WRITTEN.read }}</button></div>
          <div v-for="r in rows" :key="r.what" class="ch-checks__row" :class="{ 'ch-checks__row--no': r.failed || r.left }"><i aria-hidden="true"></i><span>{{ r.what }}</span><small>{{ r.said }}</small></div>
          <template v-if="chapter.fixes.length"><button type="button" class="ch-x ch-x--go ch-checks__more" :aria-expanded="showFixes" @click="showFixes = !showFixes">{{ showFixes ? COMMON.fold : WRITTEN.fixes(chapter.fixes.length) }}</button>
            <div v-for="(f, i) in showFixes ? chapter.fixes : []" :key="i" class="ch-ba"><div class="ch-ba__old ui-serif"><b>{{ WRITTEN.before }}</b>{{ f.before }}</div><div class="ch-ba__new ui-serif"><b>{{ WRITTEN.after }}</b>{{ f.after || WRITTEN.cut }}</div><div v-if="f.why" class="ch-ba__why">{{ f.why }}</div></div></template></div>
        <SayBar v-model="draft.now" :hint="WRITTEN.opinion" :label="WRITTEN.opinionOn(chapter.no)" :submit="WRITTEN.submit" :busy="draft.busy" @submit="send" />
        <div v-if="draft.error" class="ch-fail" role="alert">{{ draft.error }}</div>
      </template>
    </div>`,
};
