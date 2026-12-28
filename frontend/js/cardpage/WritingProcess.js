import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SkillsUsed } from "../ui/index.js";
import { PROCESS } from "./labels.js";

const ORDER = ["thinking", "writing", "checking", "revising"];
const SECTION_OF = { thinking: "thought", writing: "wrote", checking: "found", revising: "changed" };

// 写章过程：正文上面一行小字。写的时候写着 AI 正在做什么（想、写、查、改，换一步字跟着换），写完一直留着。
// 默认收着，点一下往下展开看具体过程，做到哪出到哪。
// process：{ phase: thinking | writing | checking | revising | null（没在干）,
//           thought: [句], found: [句], changed: [{ before, after }], skills: [用到的写作技巧],
//           own: [用上了作者装的哪几个 Skill] }，写在旁边的一行小字
export default {
  components: { SkillsUsed },
  props: { process: { type: Object, required: true } },
  setup(props) {
    const open = ref(false);
    const line = computed(() => {
      const { phase, changed } = props.process;
      if (!phase) return PROCESS.done;
      return phase === "revising" ? PROCESS.running.revising(changed.length) : PROCESS.running[phase];
    });
    const sections = computed(() => {
      const p = props.process;
      const items = {
        thought: p.thought.map((text) => ({ text })),
        wrote: p.skills.length ? [{ text: PROCESS.skills(p.skills) }] : [],
        found: p.found.map((text) => ({ text })),
        changed: p.changed,
      };
      if (!p.phase && !p.found.length && p.thought.length) items.found = [{ text: PROCESS.nothingFound }];
      return ORDER.map((phase) => SECTION_OF[phase]).map((key) => ({ key, items: items[key] })).filter((s) => s.items.length);
    });
    return { open, line, sections, COMMON, PROCESS };
  },
  template: `
    <div class="cp-process">
      <div class="cp-process__row"><button type="button" class="cp-process__line" :aria-expanded="open" @click="open = !open"><i :class="{ 'cp-process__on': process.phase }" aria-hidden="true"></i><span role="status">{{ line }}</span><span v-if="sections.length" class="cp-sub">{{ open ? COMMON.fold : PROCESS.see }}</span></button><SkillsUsed :names="process.own" /></div>
      <div v-if="open && sections.length" class="cp-process__body">
        <div v-for="s in sections" :key="s.key" class="cp-process__sec" :data-sec="s.key"><b>{{ PROCESS.sections[s.key] }}</b>
          <div><div v-for="(t, i) in s.items" :key="i" class="cp-process__item"><template v-if="t.after !== undefined"><q class="cp-process__old">{{ t.before }}</q><u>{{ PROCESS.to }}</u><q class="cp-process__new">{{ t.after }}</q></template><template v-else>{{ t.text }}</template></div></div></div>
      </div>
    </div>`,
};
