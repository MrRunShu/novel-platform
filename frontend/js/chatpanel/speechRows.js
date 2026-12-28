import { computed, ref } from "vue";
import { Glyph } from "../ui/index.js";
import AiText from "./AiText.js";
import { ROW } from "./labels.js";
import { useRowAction, usePanel } from "./panelContext.js";
import SkillTip from "./SkillTip.js";
import { split } from "./skillWords.js";

// 作者的话，指定的 Skill 名字是绿字。能做的事（退回、分叉……）收在左边的「⋯」里，点了在下面原地出一行，不弹浮层
export const AuthorRow = {
  components: { Glyph, SkillTip },
  props: { row: { type: Object, required: true } },
  setup(props) {
    const { replying, skills } = usePanel();
    const open = ref(false);
    return { ...useRowAction(props), replying, skills, parts: computed(() => split(props.row.text, (props.row.skills || []).map((x) => x.name))), open, ROW };
  },
  template: `
    <div class="ch-u-line">
      <button v-if="row.can?.length" type="button" class="ch-u-more" :class="{ 'ch-u-more--on': open }" :title="ROW.more" :aria-label="ROW.more" :aria-expanded="open"
              @click="open = !open"><Glyph name="more" :size="14" /></button>
      <SkillTip class="ch-u" :skills="skills"><div v-if="row.quote" class="ch-u__quote ui-one" :title="row.quote">{{ ROW.quote(row.quote) }}</div><template v-for="(p, i) in parts" :key="i"><b v-if="p.name" class="ch-skword" :data-skill="p.name">{{ p.text }}</b><template v-else>{{ p.text }}</template></template></SkillTip>
    </div>
    <div v-if="open" class="ch-u-tools">
      <button v-for="name in row.can" :key="name" type="button" class="ch-x" :disabled="replying || busy" @click="run(name)">{{ ROW.tools[name] }}</button>
    </div>
    <div v-if="row.queued" class="ch-u-sub">{{ ROW.queued }}</div>
    <div v-if="error" class="ch-fail" role="alert">{{ error }}</div>`,
};

// 他在左边做完一件事、AI 主动接话时，前面那一行小字：不是他说的，不画成气泡。能做的事和他的话一样收在「⋯」里
export const NoticeRow = {
  components: { Glyph },
  props: { row: { type: Object, required: true } },
  setup: (props) => ({ ...useRowAction(props), replying: usePanel().replying, open: ref(false), ROW }),
  template: `
    <div class="ch-hint ch-notice"><i class="ch-mk ch-mk--dot" aria-hidden="true"></i><span>{{ row.text }}</span>
      <button v-if="row.uuid" type="button" class="ch-u-more" :class="{ 'ch-u-more--on': open }" :title="ROW.more" :aria-label="ROW.more" :aria-expanded="open" @click="open = !open"><Glyph name="more" :size="14" /></button></div>
    <div v-if="open" class="ch-u-tools ch-u-tools--left"><button v-for="name in row.can" :key="name" type="button" class="ch-x" :disabled="replying || busy" @click="run(name)">{{ ROW.tools[name] }}</button></div>
    <div v-if="error" class="ch-fail" role="alert">{{ error }}</div>`,
};

// AI 的话，前面可以带一段「想的过程」，默认收着
export const AiRow = {
  components: { AiText, Glyph },
  props: { row: { type: Object, required: true } },
  setup: () => ({ open: ref(false), ROW }),
  template: `
    <template v-if="row.thought">
      <button type="button" class="ch-think" :aria-expanded="open" @click="open = !open">
        <span v-if="row.thought.running" class="ch-dots">{{ ROW.thinking }}<i></i><i></i><i></i></span><span v-else>{{ ROW.thought(row.thought.seconds) }}</span>
        <Glyph name="down" class="ch-cv" :class="{ 'ch-cv--up': open }" /></button>
      <div v-if="open" class="ch-think__body">{{ row.thought.text }}</div>
    </template>
    <div v-if="row.text" class="ch-a"><AiText :text="row.text" :streaming="!!row.streaming" /></div>`,
};
