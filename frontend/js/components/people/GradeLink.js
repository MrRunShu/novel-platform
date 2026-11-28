import { computed } from "vue";
import { resolveRef } from "../../abilities/abilityTree.js";
import { PERSON } from "../../labels.js";
import { abilityPath } from "../../nodes.js";

// 人物状态、资源上的一个等级：有引用就按现在的能力与规则算出文字（改名跟着变，被删显示"（已失效）"），
// 没有引用才显示当时存下的文字。引用能算出来时点一下跳到那一级，设定页找不到时只是文字。
export default {
  props: {
    novelId: { type: String, required: true },
    abilities: { type: Object, default: null }, // 整份能力与规则；还没取到时按存下的文字显示
    docId: { type: String, default: "" }, // "能力与规则"那份设定的 id，跳转用
    gradeRef: { type: [Array, Object], default: null },
    fallback: { type: String, default: "" },
  },
  setup(props) {
    const shown = computed(() => {
      if (!Array.isArray(props.gradeRef) || !props.abilities) return { text: props.fallback, to: "" };
      const { ok, text } = resolveRef(props.abilities, props.gradeRef);
      const to = props.docId ? abilityPath(props.novelId, props.docId, props.gradeRef) : "";
      return { text: ok ? text : PERSON.gone, to, gone: !ok };
    });
    return { shown, tip: PERSON.gradeJump };
  },
  template: `
    <router-link v-if="shown.to" :to="shown.to" class="grade-link" :class="{ 'grade-link--gone': shown.gone }" :title="tip">{{ shown.text }}</router-link>
    <span v-else>{{ shown.text }}</span>`,
};
