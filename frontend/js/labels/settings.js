// 设置窗口和聊天输入框下面一栏的界面文字。

export const SETTINGS = {
  title: "设置",
  groups: { ai: "AI 模型", storage: "存储" }, // 左边的分类
  pages: { tasks: "模型分配", providers: "服务商" },
  allProviders: "‹ 全部服务商",
};

export const PROVIDER = {
  // 服务商名字后面那句说明；表里没有的就不写
  note: { openrouter: "聚合多家服务商的模型", local: "Ollama 等，无需 API 密钥", custom: "兼容 OpenAI 接口" },
  connected: "已连接",
  addProvider: "添加服务商",
  count: (n) => `${n} 个模型 ›`,
  url: "API 地址",
  key: "API 密钥",
  keyPlaceholder: "请输入 API 密钥",
  keyFilled: "已填写",
  keyTail: (tail) => `•••• •••• ${tail}`,
  getKey: "获取 API 密钥 ›",
  show: "显示",
  hide: "隐藏",
  verify: "验证并保存",
  verifying: "验证中…",
  change: "更换",
  removeAsk: (name) => `移除后将无法使用 ${name} 的模型，已写好的内容不受影响。`,
  needPackage: (name) => `需要安装 ${name}，安装后才能连接。`,
  models: "模型",
  refreshing: "正在更新",
  gone: "服务商已不提供",
  search: "搜索模型",
  isDefault: "默认",
  rest: (n) => `其余 ${n} 个，请搜索`,
  addFound: (name) => `未找到，添加自定义模型「${name}」`,
  noList: "该服务商未提供模型列表，请手动添加模型名称。",
  modelName: "模型名称，需与服务商文档一致",
  add: "添加",
  adding: "添加中…",
  context: "上下文长度，选填",
  contextLabel: "上下文长度",
  favorite: "收藏，排在前面",
  foot: "API 密钥仅保存在本机。费用由服务商收取。",
};

export const TASKS = {
  default: "默认模型",
  defaultNote: "未单独指定的任务使用此模型",
  none: "尚未选择",
  useDefault: "使用默认模型",
  more: "更多模型 ›",
  rows: [
    { id: "chat", name: "对话", note: "问答，按要求修改内容" },
    { id: "world", name: "世界观", note: "生成设定和人物，检查冲突" },
    { id: "plot", name: "剧情推演", note: "生成卷纲、变故、选择、结果" },
    { id: "review", name: "审核", note: "检查漏洞，提出改进建议" },
    { id: "writing", name: "正文写作", note: "生成正文，按意见修改" },
    { id: "after_chapter", name: "章后更新", note: "更新人物、资源、故事线" },
  ],
  effort: "思考强度",
  model: "模型",
  followDefault: "跟随默认",
  effortUnsupported: "不支持",
  noEffort: "—",
  efforts: { "": "自动", low: "低", medium: "中", high: "高", max: "最高" },
  // 没选强度时：DeepSeek 是关着思考的（后端 llm/deepseek.py），别家交给服务商，Gemini 自己会思考
  unset: { deepseek: { name: "不思考", note: "响应最快，费用最低" }, google: { name: "自动", note: "由 Google 决定，会思考" } },
  effortNote: { "": "由服务商决定", low: "响应快，费用低", medium: "兼顾速度与质量", high: "考虑更充分，响应较慢", max: "考虑最充分，响应最慢" },
  compact: "自动压缩对话",
  compactNote: "用量越大，每次对话的费用越高",
  compactOffNote: "仅在即将超出上限时压缩",
  recommended: (percent) => (percent ? `推荐（当前模型 ${percent}%）` : "推荐"),
  off: "关闭",
  lockedOne: "当前仅有一个可用模型，无法分别指定。",
  lockedNone: "尚未连接服务商。",
  goProviders: "前往服务商 ›",
  free: "可为每项任务单独指定模型。",
};

export const STORAGE = {
  dir: "书籍保存位置",
  change: "更改",
  paste: "弹不出选文件夹的窗口，请把文件夹的路径粘贴到这里",
  path: "文件夹路径",
  example: "例如 D:\\我的小说",
  use: "用这个",
  ask: ({ dir, books }) => `换到 ${dir}。现在的位置里有 ${books} 本书，怎么处理？`,
  copy: "把书复制过去",
  leave: "只换位置，书留在原处",
  busy: {
    pick: "请在弹出的窗口里选文件夹…",
    look: "正在检查这个文件夹…",
    copy: "正在复制并核对，书多时要等几分钟，请不要关掉软件…",
    move: "正在换位置…",
  },
  done: ({ old, copied, books }) => {
    if (copied) return `已经换好，书都复制过来了。原来的那份没有删，还在 ${old}`;
    return books ? `已经换好。原来的 ${books} 本书没有动，还在 ${old}` : "已经换好。";
  },
  note: "书籍、设定和对话都保存在此文件夹。复制整个文件夹即可备份。",
};

export const CHATBAR = {
  model: "对话使用的模型",
  noModel: "未连接模型",
  effort: (label) => `思考强度：${label}`,
  usage: "上下文用量",
  used: (text) => `已用约 ${text}`,
  fillContext: "填写此模型的上下文长度 ›",
  autoAt: (percent) => `达到 ${percent}% 时自动压缩较早的内容。`,
  autoOff: "已关闭自动压缩，仅在即将超出上限时压缩。",
  compact: "压缩对话",
  compacting: "压缩中…",
  newChat: "新对话",
};
