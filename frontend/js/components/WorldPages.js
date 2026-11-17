import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { nodePath, objectRef } from "../nodes.js";

// 照画布 .pages .pg / pturn / pdot：每页占 6 秒一格，整圈 = 份数 × 6 秒，第 k 页延迟 k×6 秒。
// 一页的节奏（秒）：0.252 前停在右 12px 的透明态，0.756 淡入到位，停到 6.0，6.51 淡出到左 18px。
// 画布写死 7 份（百分比按 42 秒算），这里按份数 N 现算百分比，N=7 时与画布完全相同。
const SLOT_S = 6;
const T = { hold: 0.252, in: 0.756, stay: 6, out: 6.51 };
const JUMP_OFFSET_MS = 1500; // 跳页后落在该页刚淡入完整可见之后
const STYLE_ID ="world-pages-keyframes";

function keyframesCss(n) {
  const total = n * SLOT_S;
  const p = (t) => `${+((t / total) * 100).toFixed(3)}%`;
  const turn = (extra) => `opacity:0;transform:translateX(${extra})`;
  return `
@keyframes pturn-${n}{
0%{${turn("12px")};pointer-events:none}
${p(T.hold)}{${turn("12px")};pointer-events:none;animation-timing-function:cubic-bezier(.2,.7,.3,1)}
${p(T.in)}{opacity:1;transform:translateX(0);pointer-events:auto}
${p(T.stay)}{opacity:1;transform:translateX(0);animation-timing-function:cubic-bezier(.6,0,.85,.35)}
${p(T.out)}{${turn("-18px")};pointer-events:none}
100%{${turn("-18px")};pointer-events:none}}
@keyframes pdot-${n}{
0%{background:var(--dot-off);width:7px}
${p(T.hold)}{background:var(--dot-off);width:7px}
${p(T.in)}{background:var(--deep);width:20px}
${p(T.stay)}{background:var(--deep);width:20px}
${p(T.out)}{background:var(--dot-off);width:7px}
100%{background:var(--dot-off);width:7px}}`;
}

// 已补完：一次一份设定，隔 6 秒翻下一份；悬停暂停（纯 CSS 动画）
export default {
  props: { novelId: { type: String, required: true }, docs: { type: Array, required: true } },
  setup(props) {
    const count = computed(() => props.docs.length);
    const href = (d) => "#" + nodePath(props.novelId, objectRef(d.kind, d.id));
    let style = null;

    function install(n) {
      if (!style) {
        style = document.createElement("style");
        style.id = STYLE_ID;
        document.head.appendChild(style);
      }
      style.textContent = n > 1 ? keyframesCss(n) : "";
    }
    // 在渲染前就装好，免得第一帧动画名还没有定义
    install(count.value);
    onMounted(() => install(count.value));
    onBeforeUnmount(() => style?.remove());

    const anim = (i, name) => ({
      animationName: `${name}-${count.value}`,
      animationDuration: `${count.value * SLOT_S}s`,
      animationTimingFunction: name === "pdot" ? "linear" : "ease-in-out",
      animationIterationCount: "infinite",
      animationDelay: `${i * SLOT_S}s`,
    });
    const pageStyle = (i) => (count.value > 1 ? anim(i, "pturn") : {});
    const dotStyle = (i) => anim(i, "pdot");
    watch(count, install);

    // 各页、各点的动画共用同一条时间轴（延迟已含在 currentTime 里），统一拨到第 k 页进场后 1.5 秒，
    // 这样跳完仍是同一套相位，轮播自然接着走；悬停暂停的状态由 CSS 管，不受影响
    const root = ref(null);
    function jump(k) {
      for (const a of root.value?.getAnimations?.({ subtree: true }) ?? []) {
        if (/^p(turn|dot)-/.test(a.animationName ?? "")) a.currentTime = k * SLOT_S * 1000 + JUMP_OFFSET_MS;
      }
    }

    return { root, count, href, pageStyle, dotStyle, jump };
  },
  template: `
    <div class="pages" ref="root">
      <div class="glow glow--a"></div>
      <a v-for="(d, i) in docs" :key="d.id" class="pages__page" :class="{ 'pages__page--solo': count < 2 }" :href="href(d)"
         :style="pageStyle(i)">
        <span class="pages__cat">{{ d.category }}</span>
        <span class="pages__name" :title="d.name">{{ d.name }}</span>
        <span class="pages__summary">{{ d.summary }}</span>
      </a>
      <div v-if="count > 1" class="pages__dots">
        <button v-for="(d, i) in docs" :key="d.id" type="button" class="pages__dotbtn" :aria-label="'第 ' + (i + 1) + ' 份：' + d.name"
                @click.stop.prevent="jump(i)">
          <span class="pages__dot" :style="dotStyle(i)"></span>
        </button>
      </div>
    </div>`,
};
