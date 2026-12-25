import { computed, reactive, watch } from "vue";
import { readStored, writeStored } from "../storage.js";
import { chat } from "../stores/chat.js";
import Icon from "./Icon.js";

const DEFAULTS = { content: true, chat: true };

function read(key) {
  try {
    const saved = { ...DEFAULTS, ...JSON.parse(readStored(key)) };
    return saved.content || saved.chat ? saved : { ...DEFAULTS }; // 不能两块都关
  } catch {
    return { ...DEFAULTS }; // 存的不是合法 JSON
  }
}

// 创作页的三栏框架：页内目录 · 内容 · 与 AI 聊。
// 两块都开时各有 ×；关一块，另一块撑满，关掉的那块以按钮出现在最右的窄栏；不能全关。
// hasContent=false（这个对象下还没有内容）时只有聊天，铺满，目录保留。
// loading（首次数据还没到）时既不知道有没有内容，就只显示内容区的占位，不渲染聊天：免得先闪一下"有内容"或"只有聊天"。
export default {
  components: { Icon },
  props: {
    kind: { type: String, required: true }, // 页面类型：开关状态按它分别记住
    hasContent: { type: Boolean, default: true },
    loading: Boolean,
    footer: Boolean, // 内容区下方有没有一条固定的操作条（默认不滚动，放 footer 插槽）
    noToc: Boolean, // 收起页内目录（故事卡的聚焦模式：内容要宽）
    noChat: Boolean, // 这一页现在没有聊天（不属于任何卷的新故事卡页：卡建好了才有地方聊）：只剩内容，关不掉
    needChat: Boolean, // 有一件事正等着这一页的聊天去做：聊天栏关着就打开，页面刚建出来时也算
  },
  setup(props) {
    const key = `novel-platform.frame.${props.kind}`;
    const open = reactive(read(key));
    const chatFirst = computed(() => !props.loading && !props.hasContent);
    const showContent = computed(() => props.loading || props.noChat || (!chatFirst.value && open.content));
    const showChat = computed(() => !props.loading && !props.noChat && (chatFirst.value || open.chat));
    const both = computed(() => showContent.value && showChat.value);
    const showToc = computed(() => !props.noToc && (showContent.value || chatFirst.value));
    const showRail = computed(() => !props.loading && !props.noChat && !chatFirst.value && !both.value);

    function toggle(name) {
      const other = name === "content" ? "chat" : "content";
      if (open[name] && !open[other]) return;
      open[name] = !open[name];
      writeStored(key, JSON.stringify(open));
    }

    // 页面上点了要用聊天的按钮（引用、批注发给 AI）而聊天栏关着：打开它
    watch(() => chat.showTick, () => props.noChat || open.chat || toggle("chat"));
    watch(() => props.needChat, (need) => need && !props.noChat && !open.chat && toggle("chat"), { immediate: true });

    return { open, showContent, showChat, both, showToc, showRail, toggle };
  },
  template: `
    <div class="frame" :class="{ 'frame--chat-off': !showChat }" :data-kind="kind">
      <div v-if="showToc" class="frame__toc"><slot name="toc" /></div>

      <section v-if="showContent" class="frame__card" aria-label="内容">
        <button v-if="both" type="button" class="frame__close" aria-label="关闭内容" @click="toggle('content')">×</button>
        <div class="frame__scroll" :class="{ 'frame__scroll--closable': both }"><slot /></div>
        <div v-if="footer" class="frame__foot"><slot name="footer" /></div>
      </section>

      <!-- 聊天顶上只有一行（对话名，聊天面板自己画）；× 盖在这一行右端，--closable 时这一行给它让出位置 -->
      <aside v-if="showChat" class="frame__chat" :class="{ 'frame__chat--wide': !showContent, 'frame__chat--closable': both }" aria-label="与 AI 聊">
        <button v-if="both" type="button" class="frame__close" aria-label="关闭与 AI 聊" @click="toggle('chat')">×</button>
        <div class="frame__chat-body"><slot name="chat" /></div>
      </aside>

      <div v-if="showRail" class="frame__rail" role="toolbar" aria-label="已关闭的组件">
        <button v-if="!open.content" type="button" class="rail-btn lit" title="内容" aria-label="打开内容" @click="toggle('content')">
          <Icon name="panel" :size="22" :stroke="1.8" />
        </button>
        <button v-if="!open.chat" type="button" class="rail-btn lit" title="与 AI 聊" aria-label="打开与 AI 聊" @click="toggle('chat')">
          <Icon name="chat" :size="22" :stroke="1.8" />
        </button>
      </div>
    </div>`,
};
