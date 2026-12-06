import Icon from "./Icon.js";
import ChapterLines from "./lines/ChapterLines.js";
import PopMenu from "./PopMenu.js";

// 一行最多露出几个标签、单个标签最宽几个汉字；超出的标签折成一个"+N"，免得人物行被标签撑高
const TAG_MAX_SHOWN = 3;
const TAG_MAX_CHARS = 8;

// "一行摘要、点开进入、底部＋新增" 的子项列表：派系的人物、类别下的设定、故事卡下的章都用它。
// item.tags 里的项是字符串，或 {text, kind}（kind：ai / mine，给"AI 写的""你改过"上色）；item.meta 是名字旁的一小段灰字（字数）；
// item.dots（线色的 style 串）和 item.badge 是名字后面的几个小色点和一小段灰字（人物行的相关的线、"资源 N"）；
// item.tension（0–5，0 或没有就不显示）是行最右边的张力分，4、5 分深绿底。
// item.paper 让这一行用稿纸色（章）；item.live 是这一行正在被 AI 写（名字前一个金色呼吸小点）；item.planned 是待写的章（虚线框，没有正文）。
// item.lines（可选）是这一行涉及的线（章表每章一行线胶囊，见 ChapterLines）。
// item.action（可选）是行尾菜单左边的一个主按钮：{label, run, disabled}（待写章的"写这一章"）。
// item.menu（可选）是行尾"…"菜单的项：[{label, run, warm, disabledReason}]；有 disabledReason 的项灰掉，原因写在项后面。
// 点＋新增后，父级把 adding 设为 true，并在 form 插槽里放表单。
export default {
  components: { ChapterLines, Icon, PopMenu },
  props: {
    items: { type: Array, required: true }, // [{key, title, tags, meta, summary, to, muted, paper, menu}]
    title: { type: String, default: "" },
    addLabel: { type: String, default: "" },
    adding: { type: Boolean, default: false },
    emptyText: { type: String, default: "" },
    onAdd: Function,
  },
  setup() {
    const shownTags = (tags) => (tags ?? []).slice(0, TAG_MAX_SHOWN);
    const hiddenTags = (tags) => (tags ?? []).slice(TAG_MAX_SHOWN);
    // 宽度 = N 个汉字 + 药丸左右内边距（20px），写成 calc 让它跟着字号走
    const tagStyle = { maxWidth: `calc(${TAG_MAX_CHARS}em + 20px)` };
    return { shownTags, hiddenTags, tagStyle };
  },
  template: `
    <section class="items">
      <span v-if="title" class="items__title">{{ title }}</span>
      <div class="items__list">
      <div v-for="it in items" :key="it.key" class="items__line">
        <div class="items__main">
          <router-link class="items__row lit" :class="{ 'items__row--muted': it.muted, 'items__row--paper': it.paper, 'items__row--planned': it.planned, 'items__row--menu': it.menu, 'items__row--act': it.action }"
                       :to="it.to" :aria-label="'打开' + it.title">
            <span v-if="it.live" class="items__live" aria-hidden="true"></span>
            <span class="items__name" :title="it.title">{{ it.title }}</span>
            <span class="items__tail" :class="{ 'items__tail--boxed': it.tags?.length }">
              <span v-for="t in shownTags(it.tags)" :key="t.text ?? t" class="pill-tag pill-tag--capped" :class="t.kind && 'pill-tag--' + t.kind" :style="tagStyle" :title="t.text ?? t">{{ t.text ?? t }}</span>
              <span v-if="hiddenTags(it.tags).length" class="pill-tag pill-tag--more" :title="hiddenTags(it.tags).map((t) => t.text ?? t).join('、')">+{{ hiddenTags(it.tags).length }}</span>
              <span v-if="it.dots?.length" class="items__dots" :aria-label="it.dotsLabel" role="img"><i v-for="(d, i) in it.dots" :key="i" :style="d"></i></span>
              <span v-if="it.badge" class="items__meta">{{ it.badge }}</span>
              <span v-if="it.meta" class="items__meta">{{ it.meta }}</span>
              <span class="items__summary">{{ it.summary }}</span>
              <span v-if="it.tension" class="tz-score" :class="{ 'tz-score--hi': it.tension >= 4 }" :title="'张力 ' + it.tension + ' 分'" :aria-label="'张力 ' + it.tension + ' 分'" role="img">{{ it.tension }}</span>
            </span>
          </router-link>
          <button v-if="it.action" type="button" class="soft-btn soft-btn--deep items__act" :disabled="it.action.disabled" @click="it.action.run()">{{ it.action.label }}</button>
          <div v-if="it.menu" class="items__menu">
            <PopMenu :width="250" align="right" down>
              <template #trigger="{ open, toggle }">
                <button type="button" class="items__more lit" :aria-label="'「' + it.title + '」的更多操作'" :aria-expanded="open" @click="toggle">
                  <Icon name="more" :size="20" />
                </button>
              </template>
              <template #default="{ close }">
                <button v-for="m in it.menu" :key="m.label" type="button" class="pop__item" :class="[m.warm && 'pop__item--delete', !m.disabledReason && 'lit']"
                        :disabled="!!m.disabledReason" @click="close(); m.run()">
                  <span>{{ m.label }}</span><span v-if="m.disabledReason" class="pop__hint">{{ m.disabledReason }}</span>
                </button>
              </template>
            </PopMenu>
          </div>
        </div>
        <div v-if="it.lines?.length" class="items__lines"><ChapterLines :lines="it.lines" /></div>
      </div>
      <div v-if="!items.length && emptyText" class="items__empty">{{ emptyText }}</div>
      </div>
      <slot v-if="adding" name="form" />
      <button v-else-if="addLabel" type="button" class="items__add lit" @click="onAdd">{{ addLabel }}</button>
    </section>`,
};
