import { onMounted, ref, watch } from "vue";
import { isEnter, isEscape, useWorld } from "./context.js";
import { PICK } from "./labels.js";
import { refToken, splitRefs } from "./refs.js";

const ZERO = "\u200B"; // 胶囊后面垫一个看不见的字，光标才落得到胶囊右边
const bare = (text) => text.replaceAll(ZERO, "");

// 能插引用的文字框。v-model 收发的是存下来的文字（引用写成 [[种类:id|名字]]），胶囊只是显示的样子。
// 打 @ 或点「＋ 引用」弹出小窗挑；退格一次删掉整颗胶囊；粘贴只留文字。
// 里面的内容由浏览器的可编辑区域管，Vue 不去重画它：重画会丢光标。
export default {
  props: {
    modelValue: { type: String, default: "" },
    label: { type: String, required: true },
    placeholder: { type: String, default: "" },
    tall: Boolean, // 多行：回车换行；不是多行时回车抛 enter
    later: Boolean, // 「以后的打算」的样子：虚线框
    disabled: Boolean,
    plain: Boolean, // 还没有东西可引用：不出「＋ 引用」，打 @ 就是 @
  },
  emits: ["update:modelValue", "enter", "escape"],
  setup(props, { emit, expose }) {
    const { book, pickRef } = useWorld();
    const box = ref(null);
    let shown = null; // 框里现在的内容；外面传回来同样的字时不重画

    function capsule(refId, name) {
      const view = book.value.resolve(refId, name);
      const el = document.createElement("span");
      el.className = "wp-ref" + (view.gone ? " wp-gone" : "");
      el.contentEditable = "false";
      el.dataset.ref = refId;
      el.dataset.name = view.name;
      for (const [cls, text] of [["wp-c1", view.head], ["wp-c2", view.name], ["wp-rx", "×"]]) {
        const part = document.createElement("span");
        part.className = cls;
        part.textContent = text;
        if (cls === "wp-rx") part.title = PICK.removeTip;
        el.append(part);
      }
      return el;
    }
    function fill(text) {
      box.value.textContent = "";
      for (const p of splitRefs(text)) box.value.append(p.ref ? capsule(p.ref, p.name) : document.createTextNode(p.text));
      shown = text;
    }
    function read() {
      let out = "";
      const walk = (node) =>
        node.childNodes.forEach((n) => {
          if (n.nodeType === Node.TEXT_NODE) out += n.nodeValue;
          else if (n.dataset?.ref) out += refToken(n.dataset.ref, n.dataset.name);
          else if (n.nodeName === "BR") out += "\n";
          else {
            if (n.nodeName === "DIV" && out && !out.endsWith("\n")) out += "\n"; // 浏览器把换行包成 div
            walk(n);
          }
        });
      walk(box.value);
      return bare(out).replace(/\n+$/, "");
    }
    function sync() {
      shown = read();
      if (!shown) box.value.textContent = ""; // 留下一个 br 的话，占位的字出不来
      emit("update:modelValue", shown);
    }
    const putCaret = (range) => {
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    };
    function caret() {
      const sel = window.getSelection();
      if (sel.rangeCount && box.value.contains(sel.getRangeAt(0).startContainer)) return sel.getRangeAt(0).cloneRange();
      const range = document.createRange();
      range.selectNodeContents(box.value);
      range.collapse(false);
      return range;
    }
    async function pick() {
      if (props.disabled) return;
      const range = caret();
      let at = range.getBoundingClientRect();
      if (!at.width && !at.height) at = box.value.getBoundingClientRect(); // 空框里光标没有位置
      const chosen = await pickRef({ mode: "text", anchor: at });
      if (!box.value) return;
      box.value.focus();
      if (chosen) {
        const tail = document.createTextNode(ZERO);
        range.deleteContents();
        range.insertNode(tail);
        const cap = capsule(chosen.ref, chosen.name);
        cap.classList.add("wp-drop");
        range.insertNode(cap);
        range.setStart(tail, 1);
        range.collapse(true);
        sync();
      }
      putCaret(range);
    }
    function onInput(e) {
      const sel = window.getSelection();
      const node = sel.anchorNode;
      const at = sel.anchorOffset;
      if (!props.plain && !e.isComposing && sel.isCollapsed && node?.nodeType === Node.TEXT_NODE && at > 0 && /[@＠]/.test(node.nodeValue[at - 1])) {
        node.deleteData(at - 1, 1);
        sync();
        pick();
        return;
      }
      sync();
    }
    // 光标紧挨着胶囊右边：退格删掉整颗
    function capsuleBefore() {
      const sel = window.getSelection();
      if (!sel.rangeCount || !sel.isCollapsed) return null;
      let node = sel.anchorNode;
      if (node.nodeType === Node.TEXT_NODE) {
        if (bare(node.nodeValue.slice(0, sel.anchorOffset))) return null;
        node = node.previousSibling;
      } else node = node.childNodes[sel.anchorOffset - 1];
      while (node && node.nodeType === Node.TEXT_NODE && !bare(node.nodeValue)) node = node.previousSibling;
      return node?.dataset?.ref ? node : null;
    }
    function onKey(e) {
      if (isEscape(e)) emit("escape", e);
      else if (isEnter(e) && !props.tall) {
        e.preventDefault();
        emit("enter");
      } else if (e.key === "Backspace" && !e.isComposing) {
        const cap = capsuleBefore();
        if (!cap) return;
        e.preventDefault();
        cap.remove();
        sync();
      }
    }
    function onPaste(e) {
      e.preventDefault();
      const text = e.clipboardData.getData("text/plain");
      document.execCommand("insertText", false, props.tall ? text : text.replace(/[\r\n]+/g, " "));
    }
    function onClick(e) {
      if (!e.target.classList.contains("wp-rx")) return;
      e.target.parentNode.remove();
      sync();
      box.value.focus();
    }
    onMounted(() => fill(props.modelValue));
    watch(() => props.modelValue, (text) => text !== shown && fill(text));
    expose({ focus: () => box.value?.focus() });
    return { box, pick, onInput, onKey, onPaste, onClick, PICK };
  },
  template: `
    <div class="wp-rtw" :class="{ 'wp-rtw--later': later }">
      <div ref="box" class="wp-rt" :class="{ 'wp-tall': tall }" :contenteditable="disabled ? 'false' : 'true'" spellcheck="false" role="textbox" :aria-multiline="tall" :aria-label="label" :data-ph="placeholder"
           @input="onInput" @compositionend="onInput" @keydown="onKey" @paste="onPaste" @click="onClick"></div>
      <button v-if="!plain" type="button" class="wp-rtb" :title="PICK.insertTip" :disabled="disabled" @mousedown.prevent @click="pick">{{ PICK.insert }}</button>
    </div>`,
};
