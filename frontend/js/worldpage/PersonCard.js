import { computed } from "vue";
import { refOf } from "../ui/index.js";
import { itemsIn, tierLabel, tileOf } from "./book.js";
import { useWorld } from "./context.js";
import { FACTION, PERSON } from "./labels.js";
import Pips from "./Pips.js";
import SmallDecide from "./SmallDecide.js";

// 派系里的一张小人物卡。guest：他的主要归属在别处，这里只是也列着他（虚线）。
export default {
  components: { Pips, SmallDecide },
  props: { person: { type: Object, required: true }, guest: Boolean, place: { type: String, required: true } },
  emits: ["open"],
  setup(props) {
    const { book, readonly } = useWorld();
    const self = computed(() => refOf("person", props.person.id));
    const pending = computed(() => props.person.pending && !readonly.value && !props.guest);
    const best = computed(() => {
      if (props.person.tier !== "lead" || props.guest) return null;
      const item = itemsIn(props.person, "ability").find((x) => x.ref);
      return item ? tileOf(book.value, item, PERSON.tile) : null;
    });
    const home = computed(() => FACTION.home(book.value.homeName(props.person)));
    return { book, self, pending, best, home, tierLabel, FACTION };
  },
  template: `
    <div class="wp-p" :class="['wp-' + person.tier, { 'wp-guest': guest, 'wp-pend': pending }]" :data-card="self + '@' + place">
      <button type="button" class="wp-pb" :title="guest ? home : FACTION.personTip" @click="$emit('open', $event)">
        <span class="wp-band"><span class="ui-one">{{ guest ? home : tierLabel(person.tier) }}</span><Pips v-if="!guest" :tier="person.tier" /></span>
        <span class="wp-pname" :title="person.name">{{ person.name }}</span><span class="wp-pone">{{ book.plain(person.one) }}</span>
        <span v-if="best" class="wp-pst"><span class="wp-ref wp-still"><span class="wp-c1">{{ best.head }}</span><span class="wp-c2">{{ best.name }}</span></span></span>
        <span class="wp-wm" aria-hidden="true" :data-mark="person.name[0]"></span></button>
      <SmallDecide v-if="pending" class="wp-pacts" :target="self" :revised="person.revised" />
    </div>`,
};
