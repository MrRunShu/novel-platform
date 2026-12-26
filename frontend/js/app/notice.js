import { shallowReactive } from "vue";

// 整个软件共用的两样，画在 App 里：底下说一句（said）、居中问一句（asking）。
const STAY = 8000; // 毫秒
export const notice = shallowReactive({ said: null, asking: null });

let timer = 0;
// undo：给了就多一个「撤销」
export function say(text, undo = null) {
  clearTimeout(timer);
  notice.said = { text, undo };
  timer = setTimeout(hush, STAY);
}
export const hush = () => (notice.said = null);

// words 是给 ConfirmDialog 的（title、gone、kept、work……）。点了并且 work 做成了是 true，取消是 false
export const ask = (words) =>
  new Promise((done) => {
    const answer = (ok) => ((notice.asking = null), done(ok));
    notice.asking = { words, answer };
  });
