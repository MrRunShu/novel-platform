import { SKILLS } from "../labels/skills.js";

// 开和关
export default {
  props: { skill: { type: Object, required: true } },
  emits: ["turn"],
  setup: () => ({ SKILLS }),
  template: `<button type="button" class="sk-switch" role="switch" :aria-checked="skill.on" :aria-label="skill.name" :title="skill.on ? SKILLS.turnOff : SKILLS.turnOn" @click="$emit('turn', !skill.on)"><i aria-hidden="true"></i></button>`,
};
