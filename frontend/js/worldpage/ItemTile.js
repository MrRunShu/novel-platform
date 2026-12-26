import { computed } from "vue";
import { tileOf } from "./book.js";
import ChangeMark from "./ChangeMark.js";
import ItemDecide from "./ItemDecide.js";
import { useWorld } from "./context.js";
import { PERSON } from "./labels.js";

// 一张牌：一项能力，或者一件资源。上半段写体系和层（或资源的状态），下半段写现在的值；点牌面去那一项的介绍。
export default {
  components: { ChangeMark, ItemDecide },
  props: { item: { type: Object, required: true } },
  setup(props) {
    const { book, openRef } = useWorld();
    const tile = computed(() => tileOf(book.value, props.item, PERSON.tile));
    const tip = computed(() => {
      const { ladder } = tile.value;
      return PERSON.jumpTip + (ladder ? `（${PERSON.level(ladder.size, ladder.at + 1)}）` : "");
    });
    return { tile, tip, openRef };
  },
  template: `
    <div class="wp-tile" :class="{ 'wp-res': item.column === 'resource', 'wp-used': item.status === 'used', 'wp-own': !item.ref || tile.gone, 'wp-prop': !!item.proposal }">
      <button type="button" class="wp-tb0" :disabled="!item.ref || tile.gone" :title="item.ref && !tile.gone ? tip : tile.name" @click="openRef(item.ref, $event)">
        <span class="wp-th"><span class="ui-one">{{ tile.head }}</span></span>
        <span class="wp-tv">{{ tile.called && tile.called + '：' }}{{ tile.name }}<template v-if="tile.value !== null"> <span class="ui-num">{{ tile.value }}</span> {{ tile.unit }}</template></span>
        <span v-if="tile.ladder" class="wp-tg"><i v-for="i in tile.ladder.size" :key="i" :class="{ 'wp-p0': i - 1 < tile.ladder.at, 'wp-c0': i - 1 === tile.ladder.at }"></i></span>
        <span v-if="tile.bar !== null" class="wp-tbar"><i :style="{ width: tile.bar + '%' }"></i></span></button>
      <ChangeMark :track="'item:' + item.id" :changes="item.changes" :last="item.last_chapter" :proposed="!!item.proposal" corner />
      <ItemDecide v-if="item.proposal" :proposal="item.proposal" />
    </div>`,
};
