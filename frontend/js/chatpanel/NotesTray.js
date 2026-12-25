import { COMPOSER } from "./labels.js";
import { usePanel } from "./panelContext.js";

// 往上展开的清单：作者写下、还没交给 AI 的意见。点一条去写下它的地方，× 删掉
export default {
  props: { notes: { type: Array, required: true } }, // [{id, kind, where, text, link}]
  emits: ["drop"],
  setup: () => ({ go: usePanel().go, COMPOSER }),
  template: `
    <div class="ch-tray">
      <div class="ch-tray__head"><b>{{ COMPOSER.notesTitle }}</b><span class="ui-pm">{{ COMPOSER.notesCount(notes.length) }}</span></div>
      <div class="ch-tray__list" data-scroll>
        <div v-for="n in notes" :key="n.id" class="ch-tray__row">
          <button type="button" class="ch-tray__go" @click="go(n.link)"><span class="ch-tray__main"><span class="ch-tray__meta"><span class="ui-kd">{{ n.kind }}</span><span>{{ n.where }}</span></span>
            <span>{{ n.text }}</span></span><span aria-hidden="true">›</span></button>
          <button type="button" class="ch-tray__x" :title="COMPOSER.dropNote" :aria-label="COMPOSER.dropNote" @click="$emit('drop', n.id)">×</button></div>
      </div>
      <div class="ch-tray__foot">{{ COMPOSER.notesFoot }}</div>
    </div>`,
};
