import InlineName from "../InlineName.js";
import PopMenu from "../PopMenu.js";
import { BEATS } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";

const EXTRAS = ["change", "why", "note"]; // 主角变化、理由、备注：可以空，空的不显示

// 节拍表里的一个节拍（一个场景）：一张小卡。
// 第一行：谁在什么地方、挂的线（色点加线名，没挂写"不挂线"）、它挂在哪张故事卡（卡名旁边"挂到故事卡…"，可改挂、不挂卡；没卡时只有这个按钮），
//   AI 提的待确认节拍在右边有"采纳""拒绝"（先采纳才能挂卡）；
// 第二行：目标、冲突、结果和价值变化三栏；有内容时再一行：主角变化、理由、备注（空的不显示）；
// 最后一行：伏笔（埋下什么、回收哪一笔），空着的主角变化、理由、备注在这一行末尾放"＋ 理由"之类的小字，平时藏起来、移上来才出，点后面的铅笔（或双击）就地填。检验打开时再多一行三项检验。
// 框线按节点状态（后端 node）：已并入正文 = 实线，卡写完待并入 = 细实线浅底，计划 = 虚线，AI 提的待确认 = 淡金虚线。
// 文字都可以就地改（save 抛错就留在输入框里显示原因）。
// 上移、下移、删除三个小按钮平时淡着，鼠标移上来或键盘聚焦才亮（触屏常亮）；它们只在同一张卡的节拍之间移动，边上的那个按钮灰掉。
export default {
  components: { InlineName, PopMenu },
  props: {
    beat: { type: Object, required: true },
    no: { type: Number, required: true }, // 第几个节拍（从 1 起）
    selectable: Boolean, // 还没合成卡、已确认：前面有勾选框
    selected: Boolean,
    verdict: { type: Object, default: null }, // 检验结果里这个节拍的 {state_changed, exposes_gap, opponent_harder, reasons}；null 不画检验行
    canUp: Boolean,
    canDown: Boolean,
    save: { type: Function, required: true }, // (字段字典) => Promise
    cards: { type: Array, default: () => [] }, // 这一卷能挂的卡 [{id, title}]
  },
  emits: ["toggle", "adopt", "reject", "move", "remove", "claim"],
  setup(props) {
    const pending = () => props.beat.state === "pending";
    const checks = () =>
      Object.entries(BEATS.checks).map(([key, text]) => {
        const ok = props.verdict[key];
        return { key, text: (ok ? "✓ " : "✕ ") + text, ok, tip: ok ? "" : props.verdict.reasons?.[key] || BEATS.checkWhy[key] };
      });
    const goalCheck = (v) => (v ? "" : BEATS.form.goalRequired);
    const filled = () => EXTRAS.filter((k) => props.beat[k]);
    const blank = () => EXTRAS.filter((k) => !props.beat[k]);
    return {
      L: BEATS, pending, checks, goalCheck, filled, blank, ML: 200,
      saver: (key) => (value) => props.save({ [key]: value }),
      lineStyle: () => (props.beat.line ? lineVars(props.beat.line.serial) : ""),
    };
  },
  template: `
    <div class="beat" :class="{ 'beat--pending': pending(), 'beat--done': beat.node === 'merged', 'beat--written': beat.node === 'written', 'beat--sel': selected }" role="group" :aria-label="'第 ' + no + ' 个节拍'">
      <span class="beat__side">
        <span class="beat__no">{{ no }}</span>
        <button v-if="selectable" type="button" class="beat__box" :aria-pressed="selected" :aria-label="L.pickLabel(no)" @click="$emit('toggle')">{{ selected ? '✓' : '' }}</button>
      </span>
      <span class="beat__body">
        <span class="beat__head">
          <span class="beat__where serif">
            <InlineName :value="beat.who" label="谁" placeholder="谁" :max="ML" :save="saver('who')"><span class="inline-name__text" :class="{ 'beat__blank': !beat.who }">{{ beat.who || '谁' }}</span></InlineName>
            <span class="beat__at">在</span>
            <InlineName :value="beat.place" label="地点" placeholder="什么地方" :max="ML" :save="saver('place')"><span class="inline-name__text" :class="{ 'beat__blank': !beat.place }">{{ beat.place || '什么地方' }}</span></InlineName>
          </span>
          <span class="beat__line" :class="{ 'beat__line--none': !beat.line }" :style="lineStyle()" :title="beat.line ? beat.line.name : ''">
            <i v-if="beat.line" class="beat__dot" aria-hidden="true"></i>{{ beat.line ? beat.line.name : L.noLine }}
          </span>
          <span v-if="!pending()" class="beat__claim">
            <span v-if="beat.card" class="beat__card serif" :title="beat.card.title">{{ beat.card.title }}</span>
            <PopMenu :width="220" down menu>
              <template #trigger="{ toggle, open }">
                <button type="button" class="beat__btn beat__btn--quiet" aria-haspopup="menu" :aria-expanded="open" @click="toggle">{{ L.claim }}</button>
              </template>
              <template #default="{ close }">
                <button v-for="c in cards" :key="c.id" type="button" role="menuitem" class="pop__item" :class="{ 'pop__item--on': beat.card && beat.card.id === c.id }" @click="close(); beat.card?.id !== c.id && $emit('claim', c.id)">{{ c.title }}</button>
                <span v-if="cards.length && beat.card" class="pop__sep"></span>
                <button v-if="beat.card" type="button" role="menuitem" class="pop__item" @click="close(); $emit('claim', null)">{{ L.unclaim }}</button>
              </template>
            </PopMenu>
          </span>
          <span v-if="pending()" class="beat__ai">
            <button type="button" class="beat__btn beat__btn--deep" @click="$emit('adopt')">{{ L.adopt }}</button>
            <button type="button" class="beat__btn" @click="$emit('reject')">{{ L.reject }}</button>
          </span>
          <span v-else class="beat__ops">
            <button type="button" class="beat__btn beat__btn--quiet" :disabled="!canUp" :aria-label="L.up + '第 ' + no + ' 个节拍'" @click="$emit('move', -1)">↑</button>
            <button type="button" class="beat__btn beat__btn--quiet" :disabled="!canDown" :aria-label="L.down + '第 ' + no + ' 个节拍'" @click="$emit('move', 1)">↓</button>
            <button type="button" class="beat__btn beat__btn--quiet" :aria-label="L.remove + '第 ' + no + ' 个节拍'" @click="$emit('remove')">{{ L.remove }}</button>
          </span>
        </span>
        <span class="beat__cols">
          <span v-for="f in ['goal', 'conflict', 'outcome']" :key="f" class="beat__col">
            <span class="beat__lbl">{{ L.field[f] }}</span>
            <InlineName :value="beat[f]" :label="L.field[f]" :placeholder="L.field[f]" :max="ML" :save="saver(f)" :validate="f === 'goal' ? goalCheck : null"><span class="inline-name__text serif" :class="{ 'beat__blank': !beat[f] }">{{ beat[f] || '—' }}</span></InlineName>
          </span>
        </span>
        <span v-if="filled().length" class="beat__extras">
          <span v-for="k in filled()" :key="k" class="beat__extra">
            <span class="beat__lbl">{{ L.field[k] }}</span>
            <InlineName :value="beat[k]" :label="L.field[k]" :placeholder="L.field[k]" :max="ML" :save="saver(k)"><span class="inline-name__text">{{ beat[k] }}</span></InlineName>
          </span>
        </span>
        <span class="beat__seed">
          <span class="beat__lbl">{{ L.field.plant }}</span>
          <InlineName :value="beat.plant" label="埋下什么" placeholder="这个场景埋下什么" :max="ML" :save="saver('plant')"><span class="inline-name__text" :class="{ 'beat__blank': !beat.plant && !beat.close_seed }">{{ beat.plant ? L.plant(beat.plant) : (beat.close_seed ? '' : L.noPlant) }}</span></InlineName>
          <span v-if="beat.close_seed" class="beat__close">{{ L.close(beat.close_seed.what) }}</span>
          <span v-if="blank().length" class="beat__adds">
            <InlineName v-for="k in blank()" :key="k" value="" :label="L.field[k]" :placeholder="L.field[k]" :max="ML" :save="saver(k)"><span class="inline-name__text beat__blank">{{ L.addExtra(L.field[k]) }}</span></InlineName>
          </span>
        </span>
        <span v-if="verdict" class="beat__checks">
          <span v-for="c in checks()" :key="c.key" class="beat__check" :class="{ 'beat__check--ok': c.ok }" :title="c.tip">{{ c.text }}<span v-if="!c.ok" class="beat__why">{{ c.tip }}</span></span>
        </span>
      </span>
    </div>`,
};
