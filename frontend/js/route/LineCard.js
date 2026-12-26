import { COMMON } from "../labels/base.js";
import { LINE_CARD, ROUTE } from "../labels/route.js";

// 线卡：鼠标停在一条路上时出现。先是不能点的样子（右上小圈 1 秒走满），走满以后固定、能点。
// 位置和出现消失的时机由 RouteCanvas 管，这里只画内容、把点了什么交出去。
export default {
  props: {
    line: { type: Object, default: null }, // { id, name, color, ink, intro, seeds }；null = 这一步无故事线。埋在的那一步认不出来时 plantStepId 是空，只写字
    pinned: Boolean,
    editable: Boolean, // 卷纲页只看：没有「插入变故」「归入故事线」
    stepNo: { type: Function, required: true }, // (步的 id) => 第几步
  },
  emits: ["insert", "join", "view", "locate"],
  setup: () => ({ LINE_CARD, ROUTE, COMMON }),
  template: `
    <div class="rt-linecard" :class="pinned ? 'rt-linecard--pin' : 'rt-linecard--pre'" role="group" :aria-label="line ? LINE_CARD.group(line.name) : LINE_CARD.none"
         :style="line ? { '--rt-lc': line.color, '--rt-ink': line.ink } : null">
      <template v-if="editable">
        <button type="button" class="rt-linecard__act" :tabindex="pinned ? 0 : -1" @click="$emit('insert')">{{ LINE_CARD.insert }}</button>
        <button type="button" class="rt-linecard__act" data-needs="lines" :tabindex="pinned ? 0 : -1" @click="$emit('join')">{{ line ? LINE_CARD.change : LINE_CARD.join }}</button>
      </template>
      <div class="rt-linecard__head"><i class="rt-linecard__sw"></i>
        <button v-if="line" type="button" class="rt-linecard__name" :tabindex="pinned ? 0 : -1" @click="$emit('view')"><b>{{ line.name }}</b><span>{{ COMMON.see }}</span></button>
        <span v-else class="rt-linecard__name"><b>{{ LINE_CARD.none }}</b></span>
        <span class="rt-linecard__state">{{ pinned ? LINE_CARD.pinned : LINE_CARD.pinning }}</span>
        <svg class="rt-ring" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><circle class="rt-ring__bg" cx="8" cy="8" r="6"></circle><circle class="rt-ring__fg" cx="8" cy="8" r="6"></circle></svg>
      </div>
      <div v-if="line && line.intro" class="rt-linecard__intro">{{ line.intro }}</div>
      <template v-if="line">
        <div class="rt-linecard__sub">{{ line.seeds && line.seeds.length ? (pinned ? LINE_CARD.seedsPinned : LINE_CARD.seeds) : LINE_CARD.noSeeds }}</div>
        <div v-if="line.seeds && line.seeds.length" class="rt-linecard__seeds" data-scroll="list">
          <div v-for="s in line.seeds" :key="s.id" class="rt-seed">
            <button type="button" class="rt-seed__row" :disabled="!s.plantStepId" :tabindex="pinned ? 0 : -1" @click="$emit('locate', s.plantStepId)">
              <em class="rt-seed__mk">{{ LINE_CARD.plant }}</em><span v-if="s.plantStepId" class="rt-seed__no">{{ ROUTE.step(stepNo(s.plantStepId)) }}</span><span class="rt-seed__text">{{ s.plantText }}</span></button>
            <button v-if="s.closeStepId" type="button" class="rt-seed__row" :tabindex="pinned ? 0 : -1" @click="$emit('locate', s.closeStepId)">
              <em class="rt-seed__mk rt-seed__mk--close">{{ LINE_CARD.close }}</em><span class="rt-seed__no">{{ ROUTE.step(stepNo(s.closeStepId)) }}</span><span class="rt-seed__text">{{ s.closeText }}</span></button>
          </div>
        </div>
      </template>
    </div>`,
};
