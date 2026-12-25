import { computed, ref } from "vue";
import { PROCESS } from "./labels.js";

const ORDER = ["thinking", "writing", "checking", "revising"];
const SECTION_OF = { thinking: "thought", writing: "wrote", checking: "found", revising: "changed" };

// 写章过程：正文上面一行小字，写着 AI 正在做什么（想、写、查、改，换一步字跟着换）；写完变成「想了多久，改了几处」，一直留着。
// 默认收着，点一下往下展开看具体过程：四段各一份，做到哪出到哪，正在做的那段标「进行中」；查、改有几轮就按先后接着列。
// process：{ phase: thinking | writing | checking | revising | null（没在干）, interrupted, seconds,
//           thought: [句], wrote: 一句, found: [句], changed: [{ before, after }] }
export default {
  props: { process: { type: Object, required: true } },
  setup(props) {
    const open = ref(false);
    const running = computed(() => !!props.process.phase);
    const changes = computed(() => (props.process.changed || []).length);
    const line = computed(() => {
      const p = props.process;
      if (p.phase === "revising") return PROCESS.running.revising(changes.value);
      if (p.phase) return PROCESS.running[p.phase];
      if (p.interrupted) return PROCESS.interrupted;
      return PROCESS.done(PROCESS.seconds(p.seconds || 0), changes.value);
    });
    const sections = computed(() => {
      const p = props.process;
      const items = {
        thought: (p.thought || []).map((text) => ({ text })),
        wrote: p.wrote ? [{ text: p.wrote }] : [],
        found: (p.found || []).map((text) => ({ text })),
        changed: (p.changed || []).map((c) => ({ before: c.before, after: c.after })),
      };
      return ORDER.map((phase) => ({ key: SECTION_OF[phase], now: p.phase === phase, items: items[SECTION_OF[phase]] }))
        .filter((s) => s.items.length || s.now)
        .map((s) => (s.key === "found" && !s.items.length && !s.now ? { ...s, items: [{ text: PROCESS.nothingFound }] } : s));
    });
    return { open, running, line, sections, PROCESS };
  },
  template: `
    <div class="cp-process">
      <button type="button" class="cp-process__line" :class="{ 'cp-process__line--open': open }" :aria-expanded="open" :title="PROCESS.toggle" @click="open = !open">
        <i v-if="running" class="cp-process__dot" aria-hidden="true"></i><span role="status">{{ line }}</span>
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M4.500 2.500 8 6l-3.500 3.500" fill="none" stroke="currentColor" stroke-width="1.500" stroke-linecap="round" stroke-linejoin="round" /></svg>
      </button>
      <div v-if="open" class="cp-process__body">
        <div v-for="s in sections" :key="s.key" class="cp-process__sec" :data-sec="s.key">
          <b>{{ PROCESS.sections[s.key] }}<em v-if="s.now">{{ PROCESS.now }}</em></b>
          <div v-for="(t, i) in s.items" :key="i" class="cp-process__item">
            <template v-if="t.after !== undefined"><q class="cp-process__old">{{ t.before }}</q><u>{{ PROCESS.to }}</u><q class="cp-process__new">{{ t.after }}</q></template>
            <template v-else>{{ t.text }}</template>
          </div>
        </div>
      </div>
    </div>`,
};
