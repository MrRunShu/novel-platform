import { lineVars } from "../../lines/lineColors.js";

// "线库"入口和标题前的三根小色条（画布里是前三种线色）
export default {
  setup: () => ({ vars: [1, 2, 3].map((n) => lineVars(n)) }),
  template: `<span class="lib__bars" aria-hidden="true"><i v-for="v in vars" :key="v" :style="v"></i></span>`,
};
