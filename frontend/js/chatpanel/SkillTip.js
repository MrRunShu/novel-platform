import { nextTick, onBeforeUnmount, ref } from "vue";
import { scaleOf } from "../ui/index.js";

const SHOW_AFTER = 250;
const SLACK = 2;
const EDGE = 8;

// 包着一段话。鼠标停在里面标亮的名字（带 data-skill 的）上，弹一张小卡：名字、什么时候用。
// 输入框里那层字垫在下面、收不到鼠标，所以按位置找，不看鼠标落在谁身上。
export default {
  props: { skills: { type: Array, required: true } },
  setup(props) {
    const root = ref(null);
    const card = ref(null);
    const tip = ref(null); // { name, when, x, y }，x、y 量好以前是空的
    let on = null;
    let timer = 0;
    function hide() {
      clearTimeout(timer);
      on = tip.value = null;
    }
    const under = ({ clientX: x, clientY: y }) => (box) => x >= box.left - SLACK && x <= box.right + SLACK && y >= box.top - SLACK && y <= box.bottom + SLACK;
    function move(e) {
      const words = [...root.value.querySelectorAll("[data-skill]")];
      const word = words.find((el) => [...el.getClientRects()].some(under(e)));
      if (word === on) return;
      hide();
      const skill = word && props.skills.find((x) => x.name === word.dataset.skill);
      if (!skill) return;
      on = word;
      const line = [...word.getClientRects()].find(under(e));
      timer = setTimeout(() => show(skill, line), SHOW_AFTER);
    }
    // 位置是窗口里的数，写回样式前换成缩放前的
    async function show({ name, when }, line) {
      tip.value = { name, when };
      await nextTick();
      if (!card.value) return;
      const own = card.value.getBoundingClientRect();
      const k = scaleOf(card.value);
      const x = Math.max(EDGE, Math.min(window.innerWidth - own.width - EDGE, line.left - 2));
      const above = line.top - own.height - EDGE;
      tip.value = { name, when, x: x / k, y: (above > EDGE ? above : line.bottom + EDGE) / k };
    }
    onBeforeUnmount(hide);
    return { root, card, tip, move, hide };
  },
  template: `
    <div ref="root" @mousemove="move" @mouseleave="hide" @keydown="hide" @mousedown="hide" @wheel.passive="hide"><slot />
      <Teleport to="body"><div v-if="tip" ref="card" class="ui-root ch-sktip" role="tooltip" :style="tip.x === undefined ? { visibility: 'hidden' } : { left: tip.x + 'px', top: tip.y + 'px' }"><small>/{{ tip.name }}</small><span>{{ tip.when }}</span></div></Teleport></div>`,
};
