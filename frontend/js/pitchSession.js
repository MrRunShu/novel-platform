import { api, errorText } from "./api.js";
import { changeRow } from "./chatSession.js";
import { LABELS } from "./labels.js";
import { loadNovels, novels, renameNovel } from "./stores/novel.js";

const L = LABELS.pitch;
const REQUEST_TIMEOUT_MS = 60000; // 候选要调模型：失败或太久都当没有候选，不拦着作者往下走

const novelPath = (id) => `/novels/${encodeURIComponent(id)}`;

// 一次问一题的候选卡（卖点、书名共用）：点"选这个"就定下这个候选，可先点"改几个字"改了再选。
// 返回作者定下的文字；点"跳过"是空串。regenerate 是异步函数，返回新的候选 [{text, sub?}]，卡上的"换一批"调它。
// 卡由 flowSession.answer 回调 onPick；它不属于补完的站，所以回答后折成一行（fold）。
function askOption(chat, { header, question, stationLine, subLabel, placeholder, foldTitle, candidates, regenerate }) {
  return new Promise((resolve) => {
    const row = chat.add({
      kind: "card",
      reply: null,
      payload: {
        type: "pitch",
        source: "flow",
        card: { questions: [{ id: "pick", header, question }] },
        stationLine,
        subLabel,
        placeholder,
        candidates,
        regenerate: async () => {
          row.payload.candidates = await regenerate();
        },
        onPick: (value) => resolve(value.answers?.pick?.text ?? ""),
        fold: (value) => {
          const text = value.answers?.pick?.text;
          return { title: foldTitle, summary: text || L.skipped, state: text ? "done" : "skip" };
        },
      },
    });
  });
}

// 返回 call() 的结果；失败或超时返回 fallback
async function orFallback(call, fallback) {
  const timeout = new Promise((resolve) => setTimeout(resolve, REQUEST_TIMEOUT_MS, fallback));
  try {
    return await Promise.race([call(), timeout]);
  } catch {
    return fallback;
  }
}

// 补完第 1 站（故事核与卖点）走完后：先挑卖点，再挑书名，最后把书名、卖点和核心定位写进库。
// chat 是 useChatSession 的返回；getNovelId() 当前书；onChanged() 书名或大纲变了，页面要重新取数据。
export function useBookPitch(chat, getNovelId, onChanged) {
  let epoch = 0; // 换了对话后，还在等的请求不能再往新对话里放卡
  const reset = () => void ++epoch;

  const fetchPitches = (id) => orFallback(async () => (await api("POST", `${novelPath(id)}/pitches`)).pitches, []);
  const fetchNames = (id) => orFallback(async () => (await api("POST", `${novelPath(id)}/name-suggestions`)).names, []);

  async function afterCore() {
    const mine = epoch;
    const id = getNovelId();

    const thinking = chat.add({ kind: "note", live: true, text: L.thinking });
    const pitches = await fetchPitches(id);
    chat.remove(thinking);
    if (mine !== epoch || !pitches.length) return;

    chat.add({ kind: "ai", text: L.intro });
    const asPoints = (list) => list.map((p) => ({ text: p.point, sub: p.ask }));
    let shown = pitches;
    const point = await askOption(chat, {
      header: L.pointHeader,
      question: L.pointHeader,
      stationLine: L.pointLine,
      subLabel: L.pointAsk,
      placeholder: L.pointPlaceholder,
      foldTitle: L.pointFold,
      candidates: asPoints(pitches),
      regenerate: async () => {
        const again = await fetchPitches(id);
        if (again.length) shown = again; // 没拿到新的就留着旧的
        return asPoints(shown);
      },
    });
    if (mine !== epoch || !point) return;
    // 作者自己写的卖点和候选对不上时，不乱配一条无关的核心定位：空串让后端保留大纲里原来的那一行
    const positioning = shown.find((p) => p.point === point)?.positioning ?? "";

    const thinkingNames = chat.add({ kind: "note", live: true, text: L.thinkingNames });
    const names = await fetchNames(id);
    chat.remove(thinkingNames);
    if (mine !== epoch) return;
    chat.add({ kind: "ai", text: L.namesIntro });
    const asNames = (list) => list.map((text) => ({ text }));
    const title = await askOption(chat, {
      header: L.nameHeader,
      question: L.nameHeader,
      stationLine: L.nameLine,
      placeholder: L.namePlaceholder,
      foldTitle: L.nameFold,
      candidates: asNames(names),
      regenerate: async () => {
        const again = await fetchNames(id);
        return asNames(again.length ? again : names);
      },
    });
    if (mine !== epoch) return;

    await apply(id, positioning, point, title.trim());
  }

  // 把选定的写进库：卖点和核心定位进大纲，书名非空就改书名。撤销时书名一起改回去
  async function apply(id, positioning, point, title) {
    await loadNovels();
    const before = novels.list.find((b) => b.novel_id === id)?.title ?? "";
    try {
      const res = await api("POST", `${novelPath(id)}/pitch-apply`, { point, positioning, title });
      await loadNovels();
      const row = chat.add(changeRow(L.changed, L.changedWhat(!!title), res.change_id));
      if (title) {
        row.undoCall = async () => {
          await api("POST", `${novelPath(id)}/undo/${encodeURIComponent(res.change_id)}`);
          await renameNovel(id, before);
        };
        chat.add({ kind: "ai", text: L.done });
      }
      onChanged();
    } catch (e) {
      const row = chat.add({ kind: "error", text: errorText(e) });
      row.onRetry = () => (chat.remove(row), apply(id, positioning, point, title));
    }
  }

  return { reset, afterCore };
}
