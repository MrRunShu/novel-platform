import { reactive } from "vue";

// 演示页的假后端：在内存里改 world，约定和真后端一样，等改完才算完成。
// window.__fail = "原因" 时下一次请求失败；log 收到每一次请求，测试照它断言。
export function fakeWorld(make, templates, log) {
  const state = reactive({ world: null, ...make() });
  let next = 9000;
  const id = () => ++next;
  const wait = (ms = 30) => new Promise((r) => setTimeout(r, ms));
  const answer = (name, work) => async (...args) => {
    log("请求 " + name, args.length > 1 ? args : args[0]);
    await wait();
    if (window.__fail) {
      const reason = window.__fail;
      window.__fail = "";
      throw new Error(reason);
    }
    return structuredClone(JSON.parse(JSON.stringify(work(...args) ?? null)));
  };
  const world = () => state.world;
  const byId = (list, x) => list.find((y) => String(y.id) === String(x));
  const without = (list, x) => list.splice(list.findIndex((y) => String(y.id) === String(x)), 1);
  const rules = (list) => list.map((r) => (typeof r === "string" ? { id: id(), text: r, pending: false } : { id: r.id || id(), text: r.text, pending: false }));
  const owned = (change) => {
    const person = byId(world().people, change.target.split(":")[1]);
    const [kind, key] = change.track.split(":");
    return kind === "item" ? byId(person.items, key) : kind === "relation" ? byId(person.relations, key) : kind === "text" ? person.texts.find((t) => t.key === key) : null;
  };
  // 现在的值 = 按章排的最后一次
  function settle(target, track) {
    const list = state.changes.filter((c) => c.target === target && c.track === track && !c.pending).sort((a, b) => (a.chapter?.number || 0) - (b.chapter?.number || 0));
    const last = list[list.length - 1];
    const times = list.filter((c) => c.chapter).length;
    if (target.startsWith("entry:")) return Object.assign(byId(world().entries, target.slice(6)), { one: last.to, changes: times });
    const thing = owned(last || { target, track });
    Object.assign(thing, { changes: times, last_chapter: last?.chapter?.number || 0 });
    if (!last) return;
    if (track.startsWith("relation:")) thing.now = last.to;
    else if (track.startsWith("text:")) thing.text = last.to;
    else if (thing.value != null) thing.value = Number(last.to);
    else if (thing.column === "state") Object.assign(thing, { name: last.to || thing.name, good: last.good });
    if (last.status) thing.status = last.status;
  }
  const chapterOf = (chapterId) => ({ ...state.chapters.find((c) => c.id === chapterId), deleted: false });
  const fresh = (system) => {
    const give = (items) => (items || []).forEach((x) => ((x.id ??= "n" + id()), give(x.items)));
    system.id ??= id();
    give(system.items);
    system.layers.forEach((l) => l.shared && give(l.items));
    return system;
  };
  const actions = {
    saveTags: answer("saveTags", (tags) => void (world().tags = tags)),
    createKind: answer("createKind", (body) => (world().kinds.push({ id: id(), builtin: "", initial: body.name[0], ...body }), { id: next })),
    saveKind: answer("saveKind", (kindId, body) => void Object.assign(byId(world().kinds, kindId), body)),
    removeKind: answer("removeKind", (kindId) => void ((world().entries = world().entries.filter((e) => e.kind_id !== kindId)), without(world().kinds, kindId))),
    createEntry: answer("createEntry", (body) => {
      world().entries.push({ id: id(), relations: [], later: "", spare: false, pending: false, clash: "", changes: 0, notes: [], ...body, rules: rules(body.rules) });
      return { id: next - body.rules.length };
    }),
    saveEntry: answer("saveEntry", (entryId, body) => {
      const entry = byId(world().entries, entryId);
      const waiting = entry.rules.filter((r) => r.pending); // 待确认的不在提交里，不能当成删了
      Object.assign(entry, { ...body, rules: [...rules(body.rules), ...waiting] });
    }),
    removeEntry: answer("removeEntry", (entryId) => void (without(world().entries, entryId), world().people.forEach((p) => String(p.main_affiliation) === String(entryId) && (p.main_affiliation = null)))),
    setSpare: answer("setSpare", (entryId, spare) => void (byId(world().entries, entryId).spare = spare)),
    moveEntry: answer("moveEntry", (entryId, d) => {
      const list = world().entries;
      const own = list.filter((e) => e.kind_id === byId(list, entryId).kind_id && !e.spare);
      const at = own.findIndex((e) => e.id === entryId);
      const [i, j] = [list.indexOf(own[at]), list.indexOf(own[at + d])];
      [list[i], list[j]] = [list[j], list[i]];
    }),
    createPerson: answer("createPerson", (body) => {
      const texts = [["identity", "身份"], ["secret", "秘密"], ["last_resort", "底牌"], ["stance", "立场"]].map(([key, label]) => ({ key, label, text: "", changes: 0, last_chapter: 0 }));
      world().people.push({ id: id(), way: "", later: "", pending: false, tags: [], other_affiliations: [], affiliation_changes: 0, texts, items: [], relations: [], lines: [], notes: [], ...body });
      return { id: next };
    }),
    savePerson: answer("savePerson", (personId, body) => {
      const p = byId(world().people, personId);
      const items = body.items.map((x) => ({ changes: 0, last_chapter: 0, proposal: null, ...(x.id ? byId(p.items, x.id) : {}), ...x, id: x.id || id() }));
      Object.assign(p, { ...body, items, texts: p.texts.map((t) => ({ ...t, text: body.texts.find((y) => y.key === t.key)?.text ?? t.text })) });
    }),
    removePerson: answer("removePerson", (personId) => void without(world().people, personId)),
    createRelation: answer("createRelation", ({ person_id, to, now }) => {
      byId(world().people, person_id).relations.push({ id: id(), to, to_name: "", now, changes: 0, last_chapter: 0 });
      const made = next;
      state.changes.push({ id: id(), target: "person:" + person_id, track: "relation:" + made, chapter: null, to: now, ended: false, good: null, status: null, why: "", quote: "", pending: false });
      return { id: made };
    }),
    saveRelation: answer("saveRelation", (relationId, now) => void world().people.forEach((p) => p.relations.forEach((r) => String(r.id) === String(relationId) && (r.now = now)))),
    removeRelation: answer("removeRelation", (relationId) => void world().people.forEach((p) => (p.relations = p.relations.filter((r) => String(r.id) !== String(relationId))))),
    loadChanges: answer("loadChanges", (target) => state.changes.filter((c) => c.target === target)),
    // track 是 new:state 时先建这个状态，再把「开始」记成它的第一次变化
    createChange: answer("createChange", ({ chapter_id, ...body }) => {
      if (body.track === "new:state") {
        body.track = "item:" + id();
        const person = byId(world().people, body.target.split(":")[1]);
        person.items.push({ id: next, column: "state", name: body.to, ref: "", value: null, unit: "", good: body.good, status: null, changes: 1, last_chapter: 0, proposal: null });
      }
      state.changes.push({ id: id(), pending: false, chapter: chapterOf(chapter_id), ...body });
      const made = next;
      settle(body.target, body.track);
      return { id: made, track: body.track };
    }),
    saveChange: answer("saveChange", (changeId, { chapter_id, ...body }) => {
      const c = Object.assign(byId(state.changes, changeId), body, { chapter: chapterOf(chapter_id) });
      settle(c.target, c.track);
    }),
    removeChange: answer("removeChange", (changeId) => {
      const c = byId(state.changes, changeId);
      without(state.changes, changeId);
      settle(c.target, c.track);
    }),
    decide: answer("decide", (verb, refs) => {
      for (const ref of refs) {
        const [type, key] = ref.split(":");
        const list = { entry: world().entries, person: world().people, change: state.changes }[type];
        if (type === "rule") world().entries.forEach((e) => (e.rules = verb === "accept" ? e.rules.map((r) => (String(r.id) === key ? { ...r, pending: false } : r)) : e.rules.filter((r) => String(r.id) !== key)));
        else if (type === "change") {
          const c = byId(list, key);
          owned(c).proposal = null;
          if (verb === "accept") (c.pending = false), settle(c.target, c.track);
          else without(list, key);
        } else if (verb === "accept") byId(list, key).pending = false;
        else without(list, key);
      }
    }),
    saveSystem: answer("saveSystem", (system) => {
      const saved = fresh(JSON.parse(JSON.stringify(system)));
      const at = world().systems.findIndex((s) => s.id === saved.id);
      if (at < 0) world().systems.push(saved);
      else world().systems[at] = saved;
      return saved;
    }),
    removeSystem: answer("removeSystem", (systemId) => void without(world().systems, systemId)),
    addNote: answer("addNote", (target, text) => {
      const [type, key] = target.split(":");
      byId(type === "entry" ? world().entries : world().people, key).notes.push({ id: id(), text });
    }),
    addRequirement: answer("addRequirement", (side, text) => void world().requirements[side].push({ id: id(), text })),
    removeRequirement: answer("removeRequirement", (x) => void ["want", "no"].forEach((s) => (world().requirements[s] = world().requirements[s].filter((r) => r.id !== x)))),
    draft: answer("draft", ({ type, say }) => ({ name: "守夜人", one: say + "。", rule: "天亮前不离岗", target: "灯", layer: "等级", lead: say, text: say, shared: true, 多出来的: "不该进来" })),
    loadTemplate: answer("loadTemplate", (templateId) => ({ ...templates.world(templateId) })),
    applyTemplate: answer("applyTemplate", (templateId) => {
      const { entries, systems } = templates.world(templateId);
      const t = templates.list.find((x) => x.id === templateId);
      Object.assign(world(), { entries, systems, blueprint: { main: t.id, name: t.name, one: t.one }, tags: ["群岛求生", "守灯", "正剧"] });
    }),
  };
  return { state, actions };
}
