import { addNote, chat } from "./stores/chat.js";

// 聚焦页的批注：每一处可批注的地方有一个 id（noteId）和一份描述 a = {noteId, label, target, scope}。
// target 是后端认的形状 {kind: chapter_task|chapter_end|chapter_actual|head, chapter_id?}；label 是界面上的名字；scope 是聊天对话。
// "发送"：变成输入框上方的一条说明条（chat.notes，kind 为 annotation），随下一条消息或"交给 AI"出去；
// "先留着"：只存草稿（chat.drafts），两种标记："批注未发送" 和 "批注已发送"（同一处有草稿时优先显示未发送）。都只在内存里。
export const ANNOTATION = "annotation";
export const annotationsOf = (scope) => chat.notes.filter((n) => n.scope === scope && n.kind === ANNOTATION);
export const isOpen = (noteId) => chat.annoOpen === noteId;

// 批注框里的文字：有草稿用草稿，否则是已发送的那条（再点开可以改了重发）。打一个字存一个字，所以怎么关都不丢
export const draftText = (a) => chat.drafts[a.noteId] ?? chat.notes.find((n) => n.id === a.noteId)?.text ?? "";
export const setDraft = (a, text) => (chat.drafts[a.noteId] = text);
export const markOf = (a) => {
  if (chat.drafts[a.noteId]?.trim()) return "draft";
  return chat.notes.some((n) => n.id === a.noteId) ? "sent" : "";
};

// 关批注框（"先留着"、再点一次入口、Esc 都是它）：草稿留着，空的不留
export function keep(a) {
  if (!chat.drafts[a.noteId]?.trim()) delete chat.drafts[a.noteId];
  chat.annoOpen = "";
}

export const toggle = (a) => (chat.annoOpen === a.noteId ? keep(a) : (chat.annoOpen = a.noteId));

export function send(a) {
  const value = draftText(a).trim();
  if (!value) return;
  delete chat.drafts[a.noteId];
  addNote({ id: a.noteId, scope: a.scope, kind: ANNOTATION, label: a.label, text: value, target: a.target });
  chat.annoOpen = "";
}
