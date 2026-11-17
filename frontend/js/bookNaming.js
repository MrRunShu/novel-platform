import { api, errorText } from "./api.js";
import { readStored, writeStored } from "./storage.js";
import { isUntitled, loadNovels, novels, renameNovel } from "./stores/novel.js";

const LATER = "以后再说";
const LATER_KEY = "novel-platform.name.later.";
const SUGGEST_TIMEOUT_MS = 60000; // 候选要调模型：失败或太久都当没有候选，不拦着作者

// 给书起名的两张小问题卡（开头一张固定的，补完世界观后一张带 AI 候选的）。
// 卡本身是 ChatCard 的问题卡，onPick 由 flowSession.answer 回调；chat 是 useChatSession 的返回。
export function useBookNaming(chat, getNovelId) {
  let epoch = 0; // 换了对话后，还在等的请求不能再往新对话里放卡

  const reset = () => void ++epoch;

  // 书列表以后端为准，每次问之前重新拉一次；拿不到书就当有名字，不乱问
  async function untitled(id) {
    await loadNovels();
    const book = novels.list.find((b) => b.novel_id === id);
    return !!book && isUntitled(book);
  }

  // 返回用户写下的名字；点"以后再说"或跳过是空串
  function ask(question, names = []) {
    return new Promise((resolve) => {
      chat.add({
        kind: "card",
        reply: null,
        payload: {
          type: "question",
          source: "flow",
          card: {
            questions: [{
              id: "name",
              header: "给这本书起名",
              question,
              placeholder: "给这本书起个名",
              options: [...names.map((label) => ({ label, fill: true })), { label: LATER }],
            }],
          },
          onPick: (value) => resolve(value.answers?.name?.text ?? ""),
          // 回答后折成的细行：存了书名是"书名 · 《名字》"（深绿✓），否则"书名 · 以后再说"
          fold: (value) => {
            const name = value.answers?.name?.text;
            return { title: "书名", summary: name ? `《${name}》` : LATER, state: name ? "done" : "skip" };
          },
        },
      });
    });
  }

  async function save(id, name) {
    try {
      await renameNovel(id, name);
    } catch (e) {
      const row = chat.add({ kind: "error", text: errorText(e) });
      row.onRetry = () => (chat.remove(row), save(id, name));
    }
  }

  // 开头一张：全新书开始补完前。返回后调用方再开始补完
  async function askFirst() {
    const mine = epoch;
    const id = getNovelId();
    if (!(await untitled(id)) || mine !== epoch) return;
    const name = await ask("想现在给这本书起个名吗？没想好也没关系，设定补完后我再问你一次。");
    if (name && mine === epoch) await save(id, name);
  }

  const worldComplete = async (id) => (await api("GET", `/novels/${encodeURIComponent(id)}/overview`)).world.steps.every((s) => s.done);

  async function suggestions(id) {
    const call = api("POST", `/novels/${encodeURIComponent(id)}/name-suggestions`);
    const timeout = new Promise((resolve) => setTimeout(resolve, SUGGEST_TIMEOUT_MS, null));
    try {
      return (await Promise.race([call, timeout]))?.names ?? [];
    } catch {
      return [];
    }
  }

  // 最后一张：世界观补完走完时调。书名还空、没点过"以后再说"、五站都在才问
  async function askLast() {
    const mine = epoch;
    const id = getNovelId();
    try {
      if (readStored(LATER_KEY + id) || !(await untitled(id)) || !(await worldComplete(id)) || mine !== epoch) return;
    } catch {
      return;
    }
    const status = chat.add({ kind: "note", text: "正在想名字…" });
    const names = await suggestions(id);
    chat.remove(status);
    if (mine !== epoch) return;
    const name = await ask("给这本书起个名吧？", names);
    if (mine !== epoch) return;
    if (name) await save(id, name);
    else writeStored(LATER_KEY + id, "1");
  }

  return { reset, askFirst, askLast };
}
