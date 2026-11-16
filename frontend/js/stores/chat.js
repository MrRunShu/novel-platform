import { reactive } from "vue";
import { api, errorText } from "../api.js";

// 聊天面板和各页面共用的状态。quote 是用户点了"引用"的那段内容：{ref, text}，聊天输入框读它。
// model 是全局的模型选择（不属于某个对话）：多个页面的输入区共用一份，只请求一次。
// outbox 是页面想放进某个对话的消息（写完一章的概述和确认卡）：对话面板可能没打开、或正在换对话，
// 所以先放这里，由对应对话加载完后自己取走。
export const chat = reactive({ quote: null, outbox: [], model: { current: null, options: [], loaded: false, error: "" } });

export const postToChat = (novelId, scope, message) => chat.outbox.push({ novelId, scope, message });

const QUOTE_MAX = 8000; // 引用会随消息发给后端：整页的长文不能原样塞进去

export const setQuote = (quote) => {
  chat.quote = quote && quote.text.length > QUOTE_MAX ? { ...quote, text: quote.text.slice(0, QUOTE_MAX - 1) + "…" } : quote;
};

function applyModel({ current, options }) {
  Object.assign(chat.model, { current, options, error: "" });
}

// 失败后 inflight 要清掉：否则永远拿着那次失败的结果，重试不会再发请求
let inflight = null;
export function loadModel() {
  inflight ??= api("GET", "/model")
    .then(applyModel)
    .catch((e) => {
      inflight = null;
      chat.model.error = errorText(e);
    })
    .finally(() => {
      chat.model.loaded = true;
    });
  return inflight;
}

// 选同一家就不用请求；型号用这家的默认型号。失败时把原因放进 chat.model.error，模型菜单里显示
export async function chooseModel(option) {
  if (chat.model.current?.provider === option.id) return true;
  try {
    applyModel(await api("PUT", "/model", { provider: option.id, model: option.default_model }));
    return true;
  } catch (e) {
    chat.model.error = errorText(e);
    return false;
  }
}
