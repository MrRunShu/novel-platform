// 伏笔的记号：埋设是左半圆。回收了右边再来一个半圆，中间的小点按隔了多久分三档宽；没回收是一圈圈往外荡的波纹（减少动画时不动）。
export default {
  props: {
    closed: Boolean,
    width: { type: Number, default: 0 }, // 中间那串小点的宽；0 = 两个半圆挨着
    small: Boolean, // 小号：线的画面里「相关伏笔」、图例
  },
  template: `
    <span class="lp-mark" :class="{ 'lp-mark--s': small }" aria-hidden="true"><i class="lp-half"></i>
      <template v-if="closed"><i v-if="width" class="lp-mark__dots" :style="{ width: width + 'px' }"></i><i class="lp-half lp-half--r"></i></template>
      <span v-else class="lp-ripple"><i></i><i></i><i></i></span></span>`,
};
