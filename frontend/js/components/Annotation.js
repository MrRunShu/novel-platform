import { computed, nextTick, ref, watch } from "vue";
import { LABELS } from "../labels.js";
import { discard, draftText, isOpen, keep, markOf, send, setDraft, toggle } from "../annotations.js";
import { autoGrow } from "../autogrow.js";

// 聚焦页每处可批注的地方旁边的"批注"入口（AnnoEntry：小按钮加标记）和它冒出来的批注框（AnnoPop：放在那一处下面）。
// 两者靠 annotations.js 里的共享状态对上（同一个 noteId）；a 是 {noteId, label, target, scope}。
// 批注和直接改是两条路：格子本身仍然点一下就能改，批注是让 AI 去改。
const L = LABELS.anno;

export const AnnoEntry = {
  props: { a: { type: Object, required: true }, disabled: Boolean },
  setup(props) {
    // 批注框开着的时候还在写，入口仍是“批注”按钮；点“保存”（或别的方式关框）后，有草稿才换成“批注待发送”
    const mark = () => (isOpen(props.a.noteId) && markOf(props.a) === "draft" ? "" : markOf(props.a));
    return { L, mark, open: () => isOpen(props.a.noteId), toggle: () => toggle(props.a), drop: () => discard(props.a) };
  },
  template: `
    <span class="anno">
      <button v-if="!mark()" type="button" class="anno__btn lit" :class="{ 'anno__btn--on': open() }" :aria-expanded="open()" :disabled="disabled" @click="toggle">{{ L.entry }}</button>
      <span v-else class="anno__btn anno__state" :class="'anno__state--' + mark()">
        <button type="button" class="anno__state-main" :aria-expanded="open()" :disabled="disabled || mark() === 'sent'" :title="mark() === 'draft' ? L.draftTip : ''" @click="toggle">{{ mark() === 'sent' ? L.sent : L.draft }}</button>
        <button v-if="mark() === 'draft'" type="button" class="anno__x" :aria-label="L.discard" :title="L.discard" @click="drop">×</button>
      </span>
    </span>`,
};

export const AnnoPop = {
  directives: { autoGrow },
  props: { a: { type: Object, required: true } },
  setup(props) {
    const input = ref(null);
    const text = computed({ get: () => draftText(props.a), set: (value) => setDraft(props.a, value) });
    watch(
      () => isOpen(props.a.noteId),
      async (open) => {
        if (!open) return;
        await nextTick();
        input.value?.focus();
      },
      { immediate: true },
    );
    return { L, text, input, open: () => isOpen(props.a.noteId), send: () => send(props.a), keep: () => keep(props.a) };
  },
  template: `
    <form v-if="open()" class="pl-pop" @submit.prevent="send" @keydown.esc.stop="keep">
      <span class="pl-pop-t">{{ L.title(a.label) }}</span>
      <textarea ref="input" v-model="text" v-auto-grow class="pl-pop-in" rows="2" maxlength="500" :aria-label="L.title(a.label)" :placeholder="L.placeholder"
                @keydown.enter.ctrl.prevent="send" @keydown.enter.meta.prevent="send"></textarea>
      <div class="pl-pop-b">
        <button type="submit" class="honey" :disabled="!text.trim()">{{ L.send }}</button>
        <button type="button" class="soft-btn" @click="keep">{{ L.keep }}</button>
      </div>
    </form>`,
};
