import { computed, ref } from "vue";
import { PageHeader, Popover, useDraft } from "../ui/index.js";
import { hasWorld, originOf } from "./book.js";
import { isEscape, useWorld } from "./context.js";
import { HEAD, PAGE } from "./labels.js";

const SAVED_FOR = 4000; // 刚存过以后，绿点旁那句话亮多久

// 页头：书名 / 世界观、流派基调（点了原地改三格）、「AI 读得到什么」。刚存过、正在预览时，那个按钮上改写这件事。
export default {
  components: { PageHeader, Popover },
  props: { closable: Boolean, justSaved: { type: String, default: "" }, previewing: Boolean },
  emits: ["close"],
  setup(props) {
    const { book, actions } = useWorld();
    const open = ref(false);
    const tagsNow = () => HEAD.tagFields.map((_, i) => book.value.world.tags[i] || "");
    const { draft, open: edit, save: store, drop } = useDraft(() => "world:tags/three", tagsNow);
    const tags = computed(() => tagsNow().filter(Boolean).join(" · ") || originOf(book.value.world));
    const save = () => store((three) => actions.saveTags(three.map((t) => t.trim())));
    // 三行数字照统一读取口的规矩数：备用的谁都读不到，以后的打算写章读不到
    const reads = computed(() => {
      const { entries, people, systems } = book.value.world;
      const used = entries.filter((e) => !e.spare);
      const later = [...used, ...people].filter((x) => x.later).length;
      return [
        { key: HEAD.can, text: HEAD.canText(used.length, people.length, systems.length) },
        { key: HEAD.hidden, text: HEAD.hiddenText(later), no: true },
        { key: HEAD.never, text: HEAD.neverText(entries.length - used.length), no: true },
      ];
    });
    const status = computed(() => (props.previewing ? HEAD.preview : props.justSaved ? (hasWorld(book.value.world) ? HEAD.justSaved : HEAD.chosen)(props.justSaved) : HEAD.title));
    return { open, draft, edit, drop, tags, save, reads, status, book, isEscape, HEAD, PAGE };
  },
  template: `
    <PageHeader class="wp-head" :crumb="book.world.title" :closable="closable" :close-label="PAGE.close" @close="$emit('close')">
      <template #title><h1 class="ui-head__title">{{ PAGE.title }}</h1>
        <button v-if="!draft" type="button" class="wp-tagl ui-one" :title="HEAD.tagsTip" :disabled="previewing" @click="edit">{{ tags }}<template v-if="previewing">{{ HEAD.previewTag }}</template></button></template>
      <form v-if="draft" class="wp-tagedit" @submit.prevent="save" @keydown="isEscape($event) && drop()">
        <input v-for="(f, i) in HEAD.tagFields" :key="f" v-model="draft.now[i]" type="text" class="ui-in ui-in--s" :placeholder="f" :aria-label="f" :disabled="draft.busy" maxlength="20">
        <span v-if="draft.error" class="fm-warn" role="alert">{{ draft.error }}</span>
        <button type="submit" class="ui-lk ui-lk--s" :disabled="draft.busy">{{ draft.busy ? PAGE.saving : PAGE.save }}</button>
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="draft.busy" @click="drop">{{ PAGE.cancel }}</button>
      </form>
      <Popover v-else :open="open" align-right :width="380" :label="HEAD.title" @close="open = false">
        <template #trigger><button type="button" class="wp-sync" :class="{ 'wp-just': !!justSaved && !previewing }" :aria-expanded="open" @click="open = !open"><i v-if="status !== HEAD.title"></i><span class="ui-one">{{ status }}</span></button></template>
        <div class="wp-sypop"><b>{{ HEAD.title }}</b><span>{{ HEAD.about }}</span>
          <div v-for="r in reads" :key="r.key" class="wp-syr" :class="{ 'wp-no': r.no }"><span>{{ r.key }}</span><span>{{ r.text }}</span></div></div>
      </Popover>
    </PageHeader>`,
};
export { SAVED_FOR };
