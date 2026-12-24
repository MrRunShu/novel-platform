import { computed } from "vue";
import { REVIEW } from "../labels.js";

// 并入前的审核清单：按类别分组，每条带能点的操作。只管显示，点了做什么由上层（FocusFooter）决定。
// 条数没有上限，清单自己滚；弹窗的标题和底下的按钮不动。
export default {
  props: {
    items: { type: Array, required: true }, // merge-check 的 items，上层补上 key 和 planted（记过伏笔了没有）
    acting: { type: Object, default: null }, // 正在做的那一下 {key, action}：做完前整张清单的按钮都不能点
  },
  emits: ["fix", "ignore", "plant", "insert"],
  setup(props) {
    const groups = computed(() =>
      REVIEW.groups
        .map(({ name, kinds }) => ({ name, items: props.items.filter((x) => kinds.includes(x.kind)) }))
        .filter((g) => g.items.length),
    );
    const doing = (item, action) => props.acting?.key === item.key && props.acting.action === action;
    return { groups, doing, R: REVIEW };
  },
  template: `
    <div v-if="groups.length" class="review">
      <section v-for="g in groups" :key="g.name" class="review__group">
        <h3 class="review__name">{{ g.name }}</h3>
        <ul class="review__list">
          <li v-for="item in g.items" :key="item.key" class="review__item">
            <p class="review__text">{{ item.text }}</p>
            <p v-if="item.seed" class="review__quote">原句：{{ item.seed }}</p>
            <p v-if="item.card" class="review__quote">{{ R.proposal(item.card) }}</p>
            <div class="review__acts">
              <button v-if="item.chapter_id" type="button" class="review__btn" :disabled="!!acting" @click="$emit('fix', item)">{{ R.fix }}</button>
              <template v-if="item.seed">
                <span v-if="item.planted" class="review__done" role="status">{{ R.planted }}</span>
                <button v-else type="button" class="review__btn" :disabled="!!acting" @click="$emit('plant', item)">{{ doing(item, 'plant') ? R.planting : R.plant }}</button>
              </template>
              <button v-if="item.card" type="button" class="review__btn" :disabled="!!acting" @click="$emit('insert', item)">{{ doing(item, 'insert') ? R.inserting : R.insert }}</button>
              <button type="button" class="review__btn review__btn--quiet" :disabled="!!acting" @click="$emit('ignore', item)">{{ R.ignore }}</button>
            </div>
          </li>
        </ul>
      </section>
    </div>`,
};
