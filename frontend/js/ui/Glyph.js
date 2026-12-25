// 侧栏、页头、弹层用的小图标。box 是画的时候用的格子大小。
const GLYPHS = {
  shelf: { box: 18, d: "M3.5 3v12M7 3v12M10.2 4.2l3.6 10.6M2.5 15h13" },
  overview: { box: 18, d: "M3 3h5v5H3zM10 3h5v5h-5zM3 10h5v5H3zM10 10h5v5h-5z" },
  world: { box: 18, d: "M2.7 9a6.3 6.3 0 1012.6 0 6.3 6.3 0 10-12.6 0M2.7 9h12.6M9 2.7c2.2 2 2.2 10.6 0 12.6M9 2.7c-2.2 2-2.2 10.6 0 12.6" },
  story: { box: 18, d: "M5.5 3.5h9v9M3.5 5.5h9v9h-9z" },
  lines: { box: 18, d: "M2.5 5.5c3-2.5 5 2.5 8 0s3.5-1 5 0M2.5 9.5c3-2.5 5 2.5 8 0s3.5-1 5 0M2.5 13.5c3-2.5 5 2.5 8 0s3.5-1 5 0" },
  read: { box: 18, d: "M9 4.5c-1.6-1.2-3.8-1.5-6-1v10c2.2-.5 4.4-.2 6 1 1.6-1.2 3.8-1.5 6-1v-10c-2.2-.5-4.4-.2-6 1zM9 4.5v10" },
  settings: { box: 18, d: "M3 6h5M13 6h2M3 12h2M10 12h5M8.5 6a2 2 0 104 0 2 2 0 10-4 0M5.5 12a2 2 0 104 0 2 2 0 10-4 0" },
  left: { box: 16, d: "M10 3 5 8l5 5", w: 1.5 },
  right: { box: 16, d: "M6 3l5 5-5 5", w: 1.5 },
  down: { box: 12, d: "M2.5 4.5 6 8l3.5-3.5", w: 1.5 },
  close: { box: 14, d: "M3 3l8 8M11 3l-8 8", w: 1.5 },
  more: { box: 14, d: "M1.9 7a1.1 1.1 0 102.2 0 1.1 1.1 0 10-2.2 0M5.9 7a1.1 1.1 0 102.2 0 1.1 1.1 0 10-2.2 0M9.9 7a1.1 1.1 0 102.2 0 1.1 1.1 0 10-2.2 0", fill: true },
  lock: { box: 14, d: "M3 6.5h8v5.500H3zM4.8 6.500V4.600a2.200 2.200 0 014.400 0v1.900", w: 1.3 },
  edit: { box: 14, d: "M2 12l.6-2.6L9.5 2.5l2 2L4.6 11.4 2 12z", w: 1.3 },
  search: { box: 16, d: "M2.4 7a4.6 4.6 0 109.2 0 4.6 4.6 0 10-9.2 0M10.5 10.5 14 14", w: 1.5 },
  bent: { box: 18, d: "M3 1v6h12M11.5 3.5 15 7l-3.5 3.5", w: 1.8, h: 13 },
};

export default {
  props: { name: { type: String, required: true }, size: { type: Number, default: 0 } },
  setup: (props) => ({ g: () => GLYPHS[props.name] }),
  template: `
    <svg :width="size || g().box" :height="(size || g().box) * (g().h || g().box) / g().box" :viewBox="'0 0 ' + g().box + ' ' + (g().h || g().box)" aria-hidden="true">
      <path :d="g().d" :fill="g().fill ? 'currentColor' : 'none'" :stroke="g().fill ? 'none' : 'currentColor'"
            :stroke-width="g().w || 1.4" stroke-linecap="round" stroke-linejoin="round" />
    </svg>`,
};
