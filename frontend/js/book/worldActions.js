import { hasWorld } from "../worldpage/book.js";

// 世界观页的动作（名字和参数见 worldpage/WorldPage.js）→ 发给后端。每个都等新的世界观到了才算完，没做成就抛错。
export function worldActions(book, undoBlend) {
  const { change, get } = book;
  const post = (path) => (body) => change("POST", path, body);
  const put = (path) => (id, body) => change("PUT", `${path}/${id}`, body);
  const remove = (path) => (id) => change("DELETE", `${path}/${id}`);
  const say = (path) => () => change("POST", path);
  const BLEND = "/blueprint/blend";

  return {
    saveTags: (tags) => change("PUT", "/world/tags", { tags }),
    createKind: ({ name, lead, look }) => change("POST", "/world/kinds", { name, lead, look }),
    saveKind: put("/world/kinds"),
    removeKind: remove("/world/kinds"),
    sortByTime: (id) => change("POST", `/world/kinds/${id}/sort`),
    createEntry: post("/world/entries"),
    saveEntry: put("/world/entries"),
    removeEntry: remove("/world/entries"),
    setSpare: (id, spare) => change("PUT", `/world/entries/${id}/spare`, { spare }),
    moveEntry: (id, d) => change("POST", `/world/entries/${id}/move`, { d }),
    createPerson: post("/world/people"),
    savePerson: put("/world/people"),
    removePerson: remove("/world/people"),
    createRelation: post("/world/relations"),
    saveRelation: (id, now) => change("PUT", `/world/relations/${id}`, { now }),
    removeRelation: remove("/world/relations"),
    loadChanges: (target) => get(`/world/changes?target=${target}`),
    createChange: post("/world/changes"),
    saveChange: put("/world/changes"),
    removeChange: remove("/world/changes"),
    decide: (verb, refs) => change("POST", "/world/decide", { verb, refs }),
    saveSystem: (system) => change("PUT", "/world/systems", system),
    removeSystem: remove("/world/systems"),
    addRequirement: (side, text) => change("POST", "/requirements", { side, text }),
    editRequirement: (item, text) => change("PUT", `/requirements/${item.id}`, { text }),
    removeRequirement: remove("/requirements"),
    // 还没有世界的书从这份开始，自带的问题接着在右边问；已经有了是整份换
    applyTemplate: (id) => change("POST", hasWorld(book.world.data) ? "/blueprint/replace" : "/blueprint/use", { id }),
    // 选了还没写进书的，不要了
    unuseTemplate: () => change("DELETE", "/blueprint/use"),
    // 换之前先说清：会拿走什么、留下什么
    wouldReplace: (id) => get(`/blueprint/replace?id=${id}`),
    saveTemplate: post("/blueprint/save"),
    mixPart: (part, id) => change("POST", "/blueprint/mix", { part, id }),
    startBlend: post(BLEND),
    stopBlend: say(`${BLEND}/stop`),
    redoBlend: (text) => change("POST", `${BLEND}/redo`, { text }),
    setBlendSource: (part, source) => change("PUT", `${BLEND}/source`, { part, source }),
    dropBlend: () => change("DELETE", BLEND),
    adoptBlend: say(`${BLEND}/adopt`),
    undoBlend,
    decideClash: (id, key) => change("PUT", `/blueprint/clashes/${id}`, { key }),
  };
}
