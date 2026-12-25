import { askChat, chat } from "./stores/chat.js";

// 卷纲页「我的想法」存下以后、发给 AI 之前是「想法未发送」。只在内存里，每个对话一份。
export const hasIdeaDraft = (scope) => !!chat.ideas[scope];
export const saveIdeaDraft = (scope, text) => {
  chat.ideas[scope] = text.trim();
};

// 发给 AI：当作作者在聊天里说的一句话。开流前被拒绝就放回草稿（这期间重新存过的不覆盖），再调 onRejected(原因)
export function sendIdea(novelId, scope, text, onRejected) {
  const saved = chat.ideas[scope];
  delete chat.ideas[scope];
  askChat(novelId, scope, text, [], (reason) => {
    chat.ideas[scope] ??= saved;
    onRejected(reason);
  });
}
