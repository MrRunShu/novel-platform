import { onMounted, ref } from "vue";
import { STAGE_LINE, STAGE_ROUTE } from "../labels/stageRoute.js";
import { scaleOf } from "../ui/index.js";

const EDGE = 8;

// 停在一条故事线上时的小卡片：讲什么、写过哪几处、什么还没收。只看，不挡鼠标。
export default {
  props: {
    about: { type: Object, required: true }, // stageStory.js 的 lineStory
    near: { type: Object, required: true }, // 放在哪旁边，窗口里的位置：{ x, y }，或一个框 { left, right, y }
  },
  setup(props) {
    const box = ref(null);
    const at = ref({ visibility: "hidden" });
    onMounted(() => {
      const k = scaleOf(box.value);
      const { width, height } = box.value.getBoundingClientRect();
      const { left, right, x, y } = props.near;
      const beside = right + width + EDGE < window.innerWidth ? right + 6 : left - width - 6;
      const px = right === undefined ? Math.max(EDGE, Math.min(window.innerWidth - width - EDGE, x - 30)) : beside;
      const py = y + height + 26 > window.innerHeight ? Math.max(EDGE, y - height - 16) : y + 18;
      at.value = { left: px / k + "px", top: py / k + "px" };
    });
    return { box, at, STAGE_LINE, STAGE_ROUTE };
  },
  template: `
    <div ref="box" class="sr-linecard" :style="at" role="tooltip">
      <div class="sr-linecard__head"><i :style="{ background: about.line.color }"></i><b class="ui-serif">{{ about.line.name }}</b><span>{{ STAGE_LINE.range(about.from, about.to, about.count) }}</span></div>
      <p>{{ about.line.intro || STAGE_LINE.noIntro }}</p>
      <div v-for="x in about.head" :key="x.no" class="sr-linecard__row"><span>{{ STAGE_ROUTE.chapter(x.no) }}</span><span class="ui-serif ui-one">{{ x.text }}</span></div>
      <div v-if="about.skipped" class="sr-linecard__skip">{{ STAGE_LINE.skipped(about.skipped) }}</div>
      <div v-for="x in about.tail" :key="x.no" class="sr-linecard__row"><span>{{ STAGE_ROUTE.chapter(x.no) }}</span><span class="ui-serif ui-one">{{ x.text }}</span></div>
      <div v-if="about.open.length" class="sr-linecard__open">{{ STAGE_LINE.open(about.open) }}</div>
    </div>`,
};
