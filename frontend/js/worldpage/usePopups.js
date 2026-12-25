import { ref } from "vue";
import { dropDrafts } from "../ui/drafts.js";
import { ASK } from "./labels.js";
import { placeNear } from "./lift.js";

const PICKER = { width: 348, height: 340 };

// 盖在整页上面的两样：确认框、挑引用的小窗。都是「弹出来，等作者拿定主意」，所以返回 Promise。
export function usePopups(root) {
  const picking = ref(null); // { mode, exclude, at, done }
  const asking = ref(null); // { ask: 给 ConfirmDialog 的, done }

  const ask = (question) => new Promise((done) => (asking.value = { ask: question, done }));
  function answer(ok) {
    asking.value.done(ok);
    asking.value = null;
  }
  // 删一样东西：words 是 ASK 里那一句（gone、kept），of 是它的引用；删成了，它身上没存的字一起不要
  async function askRemove({ title, gone, kept }, of, work, action = ASK.action) {
    const ok = await ask({ title, gone, kept, action, work });
    if (ok) dropDrafts(of);
    return ok;
  }
  function pickRef({ mode, anchor, exclude = [] }) {
    picking.value?.done(null);
    return new Promise((resolve) => {
      const done = (chosen) => {
        picking.value = null;
        resolve(chosen);
      };
      picking.value = { mode, exclude, done, at: placeNear(root.value, anchor, PICKER.width, PICKER.height) };
    });
  }
  return { picking, asking, ask, answer, askRemove, pickRef };
}
