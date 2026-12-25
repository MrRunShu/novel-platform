import { LATER } from "./labels.js";
import RefText from "./RefText.js";

// 「以后的打算」：棕色虚线框，条目、人物、力量体系的一项都用它。
export default {
  components: { RefText },
  props: { text: { type: String, required: true }, person: Boolean },
  setup: () => ({ LATER }),
  template: `<div class="wp-plan"><div class="wp-h">{{ LATER.title }}<span>{{ LATER.who }}{{ person ? LATER.personExtra : '' }}</span></div><div class="wp-t"><RefText :text="text" /></div></div>`,
};
