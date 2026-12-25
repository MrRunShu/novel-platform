// 图标路径来自画布；fill 的是实心图标（叶子），其余是描边；d 是数组时一个图标由多段路径组成
const ICONS = {
  menu: { d: "M4 6h16M4 12h16M4 18h16" },
  home: { d: "M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10" },
  book: { d: "M5 4h11a3 3 0 013 3v13H8a3 3 0 01-3-3zM5 17a3 3 0 013-3h11" },
  plus: { d: "M12 5v14M5 12h14" },
  gear: { d: ["M4 7h9M17 7h3M4 17h3M11 17h9", "M13 7a2 2 0 104 0 2 2 0 10-4 0zM7 17a2 2 0 104 0 2 2 0 10-4 0z"] },
  arrow: { d: "M7 17L17 7M9 7h8v8" },
  prev: { d: "M15 6l-6 6 6 6" },
  next: { d: "M9 6l6 6-6 6" },
  back: { d: "M19 12H5M11 6l-6 6 6 6" },
  forward: { d: "M5 12h14M13 6l6 6-6 6" },
  globe: { d: "M12 3a9 9 0 100 18 9 9 0 000-18zM3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18" },
  panel: { d: "M7 4h10a3 3 0 013 3v10a3 3 0 01-3 3H7a3 3 0 01-3-3V7a3 3 0 013-3zM8 9h8M8 13h8M8 17h5" },
  chat: { d: "M5 5h14a2 2 0 012 2v8a2 2 0 01-2 2h-7l-5 4v-4H5a2 2 0 01-2-2V7a2 2 0 012-2z" },
  image: { d: "M6.5 4.5h11a3 3 0 013 3v9a3 3 0 01-3 3h-11a3 3 0 01-3-3v-9a3 3 0 013-3zM7.4 10a1.6 1.6 0 103.2 0 1.6 1.6 0 10-3.2 0zM4 17l5-4 3.5 3 3-2.5 4.5 3.5" },
  search: { d: "M4.5 10.5a6 6 0 1012 0 6 6 0 10-12 0zM15 15l5 5" },
  card: { d: "M7 5h10a3 3 0 013 3v8a3 3 0 01-3 3H7a3 3 0 01-3-3V8a3 3 0 013-3zM8 10h8M8 14h5" },
  pen: { d: "M4 20l4-1 11-11-3-3L5 16zM14 6l3 3" },
  pencil: { d: ["M4 20h4L19 9a2.8 2.8 0 00-4-4L4 16v4z", "M14 6l4 4"] },
  more: {
    d: [
      "M3.2 12a1.8 1.8 0 103.6 0 1.8 1.8 0 10-3.6 0",
      "M10.2 12a1.8 1.8 0 103.6 0 1.8 1.8 0 10-3.6 0",
      "M17.2 12a1.8 1.8 0 103.6 0 1.8 1.8 0 10-3.6 0",
    ],
    fill: true,
  },
  warn: { d: "M12 9v4M12 17h.01M10.3 3.9L2.4 18a2 2 0 001.7 3h15.8a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z" },
  sparkle: {
    d: [
      "M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z",
      "M18 15l.8 2.2L21 18l-2.2.8L18 21l-.8-2.2L15 18l2.2-.8z",
    ],
  },
  send: { d: "M12 19V5M5 12l7-7 7 7" },
  down: { d: "M6 9l6 6 6-6" },
  stop: { d: "M7 7h10v10H7z", fill: true },
  leaf: {
    d: "M20 3C10 3 4 8 4 15c0 1.6.4 3 1.2 4.2C6.4 14 9.5 10.5 14 8.5 10.8 11 8.4 14.3 7.3 19.4c.9.4 1.8.6 2.7.6 7 0 10-7 10-17z",
    fill: true,
  },
};

export default {
  props: {
    name: { type: String, required: true },
    size: { type: Number, default: 24 },
    stroke: { type: Number, default: 2 },
  },
  setup: () => ({ icon: (n) => ICONS[n], paths: (n) => [].concat(ICONS[n].d) }),
  template: `
    <svg :width="size" :height="size" viewBox="0 0 24 24" aria-hidden="true"
         :fill="icon(name).fill ? 'currentColor' : 'none'" :stroke="icon(name).fill ? 'none' : 'currentColor'"
         :stroke-width="stroke" stroke-linecap="round" stroke-linejoin="round"><path v-for="p in paths(name)" :key="p" :d="p"/></svg>`,
};
