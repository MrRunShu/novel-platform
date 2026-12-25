import { computed } from "vue";
import { Glyph } from "../ui/index.js";
import { LIST, lineStatus } from "./labels.js";
import { MINI, layoutMini } from "./layout.js";
import { lineVars } from "./lineVars.js";

// 列表里的一条线：名字、人物、介绍；中间一条小起伏，右边缘＝现在；右边写到哪了。line 是带 stat 的（model.js 的 lineViews）。
export default {
  components: { Glyph },
  props: { line: { type: Object, required: true } },
  setup(props) {
    const status = computed(() => lineStatus(props.line.stat));
    const mini = computed(() => layoutMini(props.line.stat, { closed: props.line.closed }));
    return { status, mini, lineVars, LIST, MINI };
  },
  template: `
    <button type="button" class="lp-row lp-cols" :class="{ 'lp-row--closed': line.closed }" :style="lineVars(line)" :title="line.name">
      <span class="lp-info">
        <span class="lp-name"><i class="lp-sw"></i><b class="ui-one">{{ line.name }}</b><span v-if="line.closed" class="ui-kd">{{ LIST.closed }}</span><span class="lp-people ui-one">{{ (line.people || []).join('、') }}</span></span>
        <span class="lp-intro ui-one">{{ line.intro }}</span></span>
      <span class="lp-mini" role="img" :aria-label="LIST.mini(line.name, status.main)">
        <template v-if="mini">
          <svg :width="MINI.width" :height="MINI.height" :viewBox="'0 0 ' + MINI.width + ' ' + MINI.height" aria-hidden="true"><path :d="mini.d" /></svg>
          <i v-for="(p, i) in mini.dots" :key="i" class="lp-mini__dot" :class="{ 'lp-mini__dot--last': p.last, 'lp-mini__dot--hollow': p.hollow }" :style="{ left: p.x + 'px', top: p.y + 'px' }"></i>
          <i v-if="mini.tail" class="lp-mini__tail" :style="{ left: mini.tail.x + 'px', top: mini.tail.y + 'px', width: mini.tail.width + 'px' }"></i>
          <i v-if="mini.end" class="lp-mini__end" :style="{ left: mini.end.x + 'px', top: mini.end.y + 'px' }"></i>
        </template>
        <i v-if="!line.closed" class="lp-mini__now"></i>
      </span>
      <span class="lp-status"><span class="lp-status__main" :class="'lp-status__main--' + line.stat.tier">{{ status.main }}</span><span class="lp-status__more">{{ status.more }}</span></span>
      <span class="lp-row__go"><Glyph name="right" :size="12" /></span>
    </button>`,
};
