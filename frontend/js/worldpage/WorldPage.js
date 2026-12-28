import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from "vue";
import { ConfirmDialog, Notice, StateBlock, refId, refOf, refType, useTask } from "../ui/index.js";
import Blueprint from "./Blueprint.js";
import { hasWorld, indexWorld } from "./book.js";
import ChangeDrawer from "./ChangeDrawer.js";
import { provideWorld } from "./context.js";
import EntrySheet from "./EntrySheet.js";
import KindNav from "./KindNav.js";
import KindPane from "./KindPane.js";
import { ASK, BLUEPRINT, PAGE, PREVIEW } from "./labels.js";
import { cardSelector, land, liftFrom, putBack } from "./lift.js";
import { FREE } from "./newForms.js";
import NewKind from "./NewKind.js";
import PersonSheet from "./PersonSheet.js";
import PowerSystems from "./PowerSystems.js";
import RefPicker from "./RefPicker.js";
import { usePopups } from "./usePopups.js";
import WorldHeader, { SAVED_FOR } from "./WorldHeader.js";

const NOT_KINDS = ["blueprint", "systems", "new-kind"];

// 世界观页的内容区（页头加一张大卡），放在 TwoPane 的 main 插槽里。
// 外面给一整份世界观（world）和一组发请求的函数（actions），里面自己管：在看哪一类、翻开了谁、抽屉、小窗、确认框。
// 约定：actions 里每个函数返回 Promise，**等新的 world 传进来以后才算完成**；抛错时 message 是给作者看的原因。
// 要去别的页都发 go，带引用：
//   line:id｜read:章 id（第二个参数 { quote } 是要找的原文）｜page:lines（第二个参数 { person } 是只看谁的线）
// 对外的方法：open(引用) 翻开它，没有这一样是 false（kind:id 是看那一类，kind: 是头一类有内容的，requirement:id 是「我的要求」里的那一条，template:id 是预览那份模板，template: 是打开模板库，blend: 是打开融合）｜addChange(引用, track, 原文) 打开填写变化的抽屉（正文页「记为变化」过来）。
export default {
  components: { Blueprint, ChangeDrawer, ConfirmDialog, EntrySheet, KindNav, KindPane, NewKind, Notice, PersonSheet, PowerSystems, RefPicker, StateBlock, WorldHeader },
  props: {
    world: { type: Object, default: null }, // null = 还在取
    error: { type: String, default: "" }, // 没取到的原因
    chapters: { type: Array, default: () => [] }, // 写完的章：[{ id, number, name }]
    shelf: { type: Object, required: true }, // 模板库，worldtemplates/useShelf.js 造的；和聊天用同一个
    actions: { type: Object, required: true },
    closable: Boolean, // 聊天也开着，才能收起这一块
  },
  emits: ["close", "retry", "go", "quote", "blank", "say", "place"],
  setup(props, { emit, expose }) {
    const root = ref(null);
    const sheet = ref(null);
    const at = reactive({ selected: "", tab: "templates", libraryOpen: false, power: { systemId: "", path: [] } }); // 右边放哪样
    const opened = ref(null); // 翻开的：{ ref, factionId, back }
    const factionsOpen = reactive(new Set());
    const preview = ref(null); // 预览的模板：{ id, world }
    const seen = ref("");
    const justUsed = ref(false);
    const drawer = ref(null); // 变化记录：{ target, track, adding, quote }
    const { busy: busyRef, error: notice, run, clear: clearNotice } = useTask(); // 小事（确认、启用、上移……），同时只做一件
    const { picking, asking, ask, answer, askRemove, pickRef } = usePopups(root);
    const justSaved = ref({ ref: "", name: "" });
    let savedTimer = 0;
    onBeforeUnmount(() => clearTimeout(savedTimer));

    const readonly = computed(() => !!preview.value);
    const shown = computed(() => preview.value?.world || props.world);
    const book = computed(() => indexWorld(shown.value));
    const kind = computed(() => (shown.value ? book.value.kindOf(at.selected) : null));
    // 第一次拿到数据：有内容先看第一类，空书先看蓝本。正在看的那一类被删了也走这里
    watch(shown, (world) => {
      if (!world || NOT_KINDS.includes(at.selected) || kind.value) return;
      at.selected = world.entries.length ? world.kinds[0].id : "blueprint";
    }, { immediate: true });
    // 翻开的那一个不在了（别处删的、撤销掉的）：收起来
    const openedThing = computed(() => (opened.value && shown.value ? book.value.thingOf(opened.value.ref) : null));
    watch(openedThing, (thing) => !thing && opened.value && leave());
    watch(() => [at.selected, opened.value?.ref], () => emit("place", { selected: at.selected, open: opened.value?.ref || "" }));

    function leave() {
      opened.value = null;
      drawer.value = null;
    }
    // 去看这一类；没说是哪一类就看头一类有内容的
    function openKind(id) {
      preview.value = null;
      const found = props.world.kinds.find((k) => k.id === id) || props.world.kinds.find((k) => book.value.entriesOf(k.id).length);
      select(found?.id || "blueprint");
    }
    // 改到一半也照常切走：没存的字留着，回来时还是改着的样子
    function select(key) {
      if (preview.value && key === "blueprint") return exitPreview();
      leave();
      at.selected = key;
    }

    // ---- 翻开、放回、跳过去 ----
    async function lift(target, event, factionId = "", back = "") {
      const from = event?.currentTarget;
      const box = (from?.closest?.("[data-card]") || from)?.getBoundingClientRect();
      drawer.value = null;
      opened.value = { ref: target, factionId: factionId === FREE ? "" : factionId, back };
      await nextTick();
      liftFrom(sheet.value?.card, box);
    }
    async function close() {
      const mine = opened.value;
      const key = refType(mine.ref) === "person" ? `${mine.ref}@${mine.factionId || FREE}` : mine.ref;
      drawer.value = null;
      await putBack(sheet.value?.card, root.value.querySelector(cardSelector(key)));
      if (opened.value === mine) leave(); // 缩回去的这一会儿里又翻开了别的，就不收
    }
    const flip = (next) => {
      drawer.value = null;
      opened.value = { ...opened.value, ref: next };
    };
    const openPerson = (target, back) => (opened.value = { ref: target, factionId: book.value.personOf(refId(target))?.main_affiliation || "", back });
    // 点一处引用：条目翻开，人物打开大卡（记着从谁来），力量体系选中那一项
    function openRef(target, event) {
      if (book.value.resolve(target).gone) return false;
      const type = refType(target);
      const from = opened.value && refType(opened.value.ref) === "person" ? opened.value.ref : "";
      if (type === "person") {
        at.selected = book.value.factions.id;
        lift(target, event, book.value.personOf(refId(target)).main_affiliation || "", from === target ? "" : from);
      } else if (type === "entry") {
        const entry = book.value.entryOf(refId(target));
        at.selected = entry.kind_id;
        if (book.value.kindOf(entry.kind_id).builtin === "factions") factionsOpen.add(entry.id);
        lift(target, event);
      } else {
        const [systemId, ...path] = refId(target).split("/");
        leave();
        at.selected = "systems";
        at.power = { systemId: book.value.systemOf(systemId).id, path };
        land(root.value, target);
      }
    }
    function goBack() {
      drawer.value = null;
      openPerson(opened.value.back, "");
    }
    async function toOther({ ref: person, track }) {
      openPerson(person, opened.value.ref);
      await nextTick();
      drawer.value = { target: person, track };
    }

    // ---- 做一件事 ----
    // 存好以后：那张卡亮一圈，页头的绿点说一声
    function flash(target, name) {
      justSaved.value = { ref: target, name };
      clearTimeout(savedTimer);
      savedTimer = setTimeout(() => (justSaved.value = { ref: "", name: "" }), SAVED_FOR);
      if (target) land(root.value, target);
    }
    const attempt = (key, work) => run(work, key);
    const openChanges = (track) => opened.value && !readonly.value && (drawer.value = { target: opened.value.ref, track });
    provideWorld({
      book, readonly, actions: props.actions, chapters: computed(() => props.chapters), drawer, opened, busyRef,
      openRef, pickRef, ask, askRemove, attempt, flash, openChanges,
      decide: (verb, refs) => attempt(refs[0], () => props.actions.decide(verb, refs)),
      // 待确认的一条不要了，能撤销。AI 新写的按「忽略」办，以后不再提；原来就有、AI 改过的，连原来那条一起删
      discard(ref, revised) {
        if (!revised) return attempt(ref, () => props.actions.decide("reject", [ref]));
        const [kind, id] = ref.split(":");
        return attempt(ref, () => (kind === "person" ? props.actions.removePerson(id) : props.actions.removeEntry(id)));
      },
      quote: (target) => emit("quote", { ref: target, ...book.value.resolve(target) }),
    });

    // ---- 模板 ----
    function openBlueprint(tab) {
      leave();
      preview.value = null;
      Object.assign(at, { selected: "blueprint", tab, libraryOpen: true });
    }
    async function openPreview(id) {
      const world = await attempt("preview:" + id, () => props.actions.loadTemplate(id));
      if (!world) return;
      leave();
      props.shelf.look(id); // 退出预览时，它的简介开着
      preview.value = { id, world };
      at.selected = world.kinds[0].id;
    }
    function exitPreview() {
      const { id } = preview.value;
      openBlueprint("templates");
      seen.value = id;
      land(root.value, "template:" + id);
    }
    const previewed = computed(() => preview.value && props.shelf.byId(preview.value.id));
    // 还没有世界就直接用；有了先说清会换掉什么。用完留在蓝本
    const swapped = (template, work) => attempt("use:" + template.id, () => props.actions.wouldReplace(template.id)).then((found) => {
      if (!found) return false; // 没读到，原因写在上面了
      const [gone, kept] = [found.goes, found.stays].map((list) => list.map((x) => x.name));
      return ask({ title: ASK.swap.title(template.name), gone: ASK.swap.gone(gone), goneLabel: ASK.swapGone, kept: ASK.swap.kept(kept), action: BLUEPRINT.swap, plain: true, work });
    });
    async function useTemplate(template) {
      const work = () => props.actions.applyTemplate(template.id);
      if (!(await (hasWorld(props.world) ? swapped(template, work) : attempt("use:" + template.id, work)))) return;
      if (preview.value) exitPreview();
      props.shelf.open();
      at.libraryOpen = false;
      seen.value = "";
      justUsed.value = true;
      flash("", template.name);
    }

    expose({
      open(target) {
        if (!props.world) return;
        if (refType(target) === "kind") openKind(refId(target));
        else if (refType(target) === "blend") openBlueprint("mix");
        else if (refType(target) === "template") refId(target) ? openPreview(refId(target)) : openBlueprint("templates");
        else if (refType(target) === "requirement") {
          openBlueprint("requirements");
          land(root.value, target);
        } else {
          preview.value = null; // 正预览着别的模板时，要看的是这本书里的
          return openRef(target);
        }
      },
      addChange: async (target, track, text = "") => {
        openRef(target);
        await nextTick();
        drawer.value = { target, track, adding: true, quote: text };
      },
    });
    return {
      root, sheet, at, opened, openedThing, factionsOpen, preview, previewed, seen, justUsed, drawer, picking, asking, notice, clearNotice, justSaved, readonly, shown, kind,
      select, lift, close, flip, goBack, leave, answer, toOther, openPreview, exitPreview, useTemplate, busyRef, refType, refOf, BLUEPRINT, PAGE, PREVIEW,
    };
  },
  template: `
    <div ref="root" class="wp-page">
      <div v-if="!shown" class="ui-card wp-sheet">
        <StateBlock v-if="error" class="wp-center" kind="error" :text="error" @retry="$emit('retry')" />
        <StateBlock v-else class="wp-center" kind="loading" /></div>
      <template v-else>
        <WorldHeader :closable="closable" :just-saved="justSaved.name" :previewing="readonly" @close="$emit('close')" />
        <section class="ui-card wp-sheet" :class="{ 'wp-pv': readonly }" :aria-label="PAGE.title">
          <div v-if="readonly" class="wp-pvbar">
            <span class="wp-pvtag">{{ BLUEPRINT.preview }}</span><b class="ui-one" :title="previewed.name">{{ previewed.name }}</b><span class="ui-one">{{ PREVIEW.note }}</span>
            <span class="ui-sp"></span>
            <button type="button" class="ui-lk" :disabled="!shelf.beside(preview.id, -1) || busyRef" @click="openPreview(shelf.beside(preview.id, -1).id)">{{ PREVIEW.prev }}</button>
            <button type="button" class="ui-lk" :disabled="!shelf.beside(preview.id, 1) || busyRef" @click="openPreview(shelf.beside(preview.id, 1).id)">{{ PREVIEW.next }}</button>
            <button type="button" class="ui-b2" @click="exitPreview">{{ PREVIEW.exit }}</button>
            <button v-if="!world.has_written" type="button" class="ui-b1" :disabled="busyRef || preview.id === world.blueprint.main" @click="useTemplate(previewed)">
              {{ preview.id === world.blueprint.main ? BLUEPRINT.current : PREVIEW.use }}</button></div>
          <Notice class="wp-notice" :text="notice" @close="clearNotice" />
          <div class="wp-row">
            <KindNav :selected="at.selected" :preview-name="previewed?.name" @select="select" @add="select('new-kind')" />
            <div class="wp-pane" data-land>
              <NewKind v-if="at.selected === 'new-kind'" @made="select" @cancel="select(shown.kinds[0].id)" />
              <Blueprint v-else-if="at.selected === 'blueprint'" v-model:tab="at.tab" v-model:library-open="at.libraryOpen" :shelf="shelf" :seen="seen" :just-used="justUsed"
                         @preview="openPreview" @use="useTemplate" @blank="$emit('blank')" @say="$emit('say', $event)" @world="select(shown.kinds[0].id)" />
              <PowerSystems v-else-if="at.selected === 'systems'" v-model:at="at.power" />
              <KindPane v-else-if="kind" :key="kind.id" :kind="kind" :factions-open="factionsOpen" :fresh-ref="justSaved.ref" @open="lift" />
              <EntrySheet v-if="openedThing && refType(opened.ref) === 'entry'" ref="sheet" :entry="openedThing" :history-open="!!drawer"
                          @close="close" @go="flip" @history="drawer = { target: opened.ref, track: 'one' }" @removed="leave" />
              <PersonSheet v-else-if="openedThing" ref="sheet" :person="openedThing" :faction-id="opened.factionId" :back="opened.back" @close="close" @go="flip" @back="goBack"
                           @history="drawer = { target: opened.ref, track: '' }" @line="$emit('go', refOf('line', $event))" @lines="$emit('go', 'page:lines', { person: openedThing.id })" @removed="leave" />
            </div>
          </div>
          <ChangeDrawer v-if="drawer && openedThing" v-model:track="drawer.track" :target="drawer.target" :adding="drawer.adding" :quote="drawer.quote || ''" :back="opened.back"
                        @close="drawer = null" @other="toOther" @back="goBack" @chapter="(id, quote) => $emit('go', refOf('read', id), { quote })" />
        </section>
        <RefPicker v-if="picking" :mode="picking.mode" :exclude="picking.exclude" :style="{ left: picking.at.left + 'px', top: picking.at.top + 'px' }"
                   @pick="picking.done" @close="picking.done(null)" />
        <ConfirmDialog v-if="asking" v-bind="asking.ask" @done="answer(true)" @cancel="answer(false)" />
      </template>
    </div>`,
};
