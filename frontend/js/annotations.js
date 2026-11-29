import { CONSOLE } from "./labels.js";
import { addNote, askChat, chat, removeNote, requestApply } from "./stores/chat.js";

// 聚焦页的批注：每一处可批注的地方有一个 id（noteId）和一份描述 a = {noteId, label, target, scope}。
// target 是后端认的形状 {kind: chapter_task|chapter_end|chapter_actual|head, chapter_id?}；label 是界面上的名字；scope 是聊天对话。
// "发送给 AI"：变成输入框上方的一条说明条（chat.notes，kind 为 annotation），并马上请这个对话的面板替作者点一下"交给 AI"，只应用批注；
// "保存"：只存草稿（chat.drafts），两种标记："批注待发送" 和 "批注已发送"（同一处有草稿时优先显示未发送）。都只在内存里。
export const ANNOTATION = "annotation";
export const annotationsOf = (scope) => chat.notes.filter((n) => n.scope === scope && n.kind === ANNOTATION);
// chapter_body 只在前端用：后端 annotations/apply 不认它（422），也不能随普通聊天消息发出，只能由页面确认后让 AI 重写章
export const isBodyNote = (n) => n.target?.kind === "chapter_body";
export const isOpen = (noteId) => chat.annoOpen === noteId;

// 批注框里的文字：有草稿用草稿，否则是已发送的那条（再点开可以改了重发）。打一个字存一个字，所以怎么关都不丢
export const draftText = (a) => chat.drafts[a.noteId] ?? chat.notes.find((n) => n.id === a.noteId)?.text ?? "";
// 描述跟着文字一起存：批注框不经"保存"就被另一处顶掉时，这份草稿也还能变成批注条
const rememberMeta = (a) => (chat.draftMeta[a.noteId] = { label: a.label, target: a.target, scope: a.scope });
const forget = (noteId) => {
  delete chat.drafts[noteId];
  delete chat.draftMeta[noteId];
};
export const setDraft = (a, text) => {
  chat.drafts[a.noteId] = text;
  rememberMeta(a);
};
export const markOf = (a) => {
  if (chat.drafts[a.noteId]?.trim()) return "draft";
  const note = chat.notes.find((n) => n.id === a.noteId);
  if (!note) return "";
  return note.sending ? "sent" : "draft"; // 停止或失败后批注还留在输入框上方、没有真正发出去：标"未发送"，不能还写"已发送"
};

// 发送没成（停止、出错）：批注不留在输入框上方占地方，退回成"批注待发送"的草稿，回到那一章的批注框里可以改、重发、清空
export function backToDraft(ids) {
  for (const note of chat.notes.filter((n) => ids.includes(n.id))) {
    chat.drafts[note.id] = note.text;
    chat.draftMeta[note.id] = { label: note.label, target: note.target, scope: note.scope };
    removeNote(note.id);
  }
}

// 直接删掉这一处的批注：草稿、输入框上方还留着的批注条、打开着的批注框都清掉；发送中的不删（已经发出去了）
export function discard(a) {
  if (chat.notes.some((n) => n.id === a.noteId && n.sending)) return;
  forget(a.noteId);
  removeNote(a.noteId);
  if (chat.annoOpen === a.noteId) chat.annoOpen = "";
}

// 关批注框（"保存"、再点一次入口、Esc 都是它）：草稿留着，空的不留
export function keep(a) {
  if (chat.drafts[a.noteId]?.trim()) rememberMeta(a);
  else forget(a.noteId);
  chat.annoOpen = "";
}

// 这个对话里"保存"过的非空草稿：[{id, text, meta}]
// "想法未发送"（"我的想法"框点"保存"存下的想法）也是一条草稿，但不是批注：不进 draftsOf，由下面的 ideaDraft 系列单独管
const IDEA = "idea";
const ideaKey = (scope) => `${IDEA}:${scope}`;
const isIdea = (meta) => meta.target?.kind === IDEA;
export const draftsOf = (scope) =>
  Object.entries(chat.draftMeta)
    .filter(([id, meta]) => meta.scope === scope && !isIdea(meta) && chat.drafts[id]?.trim())
    .map(([id, meta]) => ({ id, text: chat.drafts[id].trim(), meta }));

// 把这个对话里所有保存过的草稿变成批注条（和"发送给 AI"的那一条一起交给 AI）；空白草稿丢掉。
// chapterIds 给了就丢掉章已不在其中的草稿（那一章被删了，批注没处可改）
export function promoteDrafts(scope, chapterIds = null) {
  const live = draftsOf(scope);
  Object.keys(chat.draftMeta).filter((id) => chat.draftMeta[id].scope === scope && !isIdea(chat.draftMeta[id])).forEach(forget);
  for (const { id, text, meta } of live) {
    const chapterId = meta.target?.chapter_id;
    if (chapterIds && chapterId && !chapterIds.has(chapterId)) continue;
    addNote({ id, scope, kind: ANNOTATION, label: meta.label, text, target: meta.target });
  }
}

export const toggle = (a) => (chat.annoOpen === a.noteId ? keep(a) : (chat.annoOpen = a.noteId));

export function send(a) {
  const value = draftText(a).trim();
  if (!value) return;
  forget(a.noteId);
  addNote({ id: a.noteId, scope: a.scope, kind: ANNOTATION, label: a.label, text: value, target: a.target });
  chat.annoOpen = "";
  requestApply(a.scope);
}

// "我的想法"框的"发送给 AI"：框里的字当作者在聊天里说的一句话（走 askChat，由这个对话的面板用聊天输入框同一条路发出去），
// 这个对话里保存过的批注草稿一起作为附带批注发出去并清掉。"重写本章"（chapter_body）的草稿后端不收，留着，由 heldBodyCount 数给界面。
// 开流前被拒绝时：草稿放回去（用户这期间重新保存过的不覆盖），再调 onRejected(原因)
export function sendIdea(novelId, scope, text, onRejected) {
  const taken = draftsOf(scope).filter((d) => !isBodyNote(d.meta));
  taken.forEach(({ id }) => forget(id));
  const sentIdea = takeIdeaDraft(scope); // 这句话就是在发想法：不再算"想法未发送"
  if (taken.some(({ id }) => id === chat.annoOpen)) chat.annoOpen = "";
  const putBack = (reason) => {
    for (const { id, text: draft, meta } of taken) {
      chat.drafts[id] ??= draft;
      chat.draftMeta[id] ??= meta;
    }
    if (sentIdea && !hasIdeaDraft(scope)) saveIdeaDraft(scope, sentIdea);
    onRejected(reason);
  };
  askChat(novelId, scope, text, taken.map(({ text: note, meta }) => ({ label: meta.label, text: note })), putBack);
}

// 这个对话里还没发的"重写本章"批注：保存的草稿加输入框上方的批注条
export const heldBodyCount = (scope) =>
  draftsOf(scope).filter((d) => isBodyNote(d.meta)).length + annotationsOf(scope).filter((n) => isBodyNote(n) && !n.sending).length;

// ---- 想法草稿：框里点"保存"之后，这句想法在被发给 AI 之前一直是"想法未发送" ----
export const hasIdeaDraft = (scope) => !!chat.drafts[ideaKey(scope)]?.trim();
export function saveIdeaDraft(scope, text) {
  const value = text.trim();
  if (!value) return discardIdeaDraft(scope);
  chat.drafts[ideaKey(scope)] = value;
  chat.draftMeta[ideaKey(scope)] = { label: CONSOLE.mineAria, scope, target: { kind: IDEA } };
}
const discardIdeaDraft = (scope) => forget(ideaKey(scope));
// 取走想法草稿（返回文字，没有就返回空串）；发给 AI 时用，发不出去再 saveIdeaDraft 放回
export function takeIdeaDraft(scope) {
  const text = hasIdeaDraft(scope) ? chat.drafts[ideaKey(scope)] : "";
  discardIdeaDraft(scope);
  return text;
}
// 聊天里的"交给 AI"：想法草稿作为作者的一句话走和输入框发送同一条路（askChat）；开流前被拒绝就放回草稿（这期间重新保存过的不覆盖）
export function sendIdeaDraft(novelId, scope, text) {
  askChat(novelId, scope, text, [], () => hasIdeaDraft(scope) || saveIdeaDraft(scope, text));
}
