import { ref } from "vue";
import { LABELS } from "../labels.js";
import ChatCard from "./ChatCard.js";

// "还有一件事停在半路"的常驻入口（补完问题卡没答完、卖点或书名还没挑）：放在消息流末尾，事情还在它就在。
// 它不是消息，不会被后面出现的卡挤成"没回答"。点"先不用"只收成一行，点那一行照样接着做。
export default {
  components: { ChatCard },
  props: {
    text: { type: String, required: true },
    label: { type: String, required: true }, // 主按钮上的字
  },
  emits: ["resume"],
  setup(props, { emit }) {
    const folded = ref(false);
    const reply = (which) => (which === "primary" ? emit("resume") : (folded.value = true));
    const payload = () => ({
      type: "confirm",
      text: props.text,
      primary: { label: props.label, action: "local" },
      secondary: { label: LABELS.resume.later, action: "local" },
    });
    return { folded, reply, payload };
  },
  template: `
    <div v-if="folded" class="trail">
      <button type="button" class="trail__row trail__row--btn" @click="$emit('resume')">
        <span class="trail__dot trail__dot--skip"></span>
        <span class="trail__text resume__text">{{ text }}</span>
      </button>
    </div>
    <ChatCard v-else :payload="payload()" :on-reply="reply" />`,
};
