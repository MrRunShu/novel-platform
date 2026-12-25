import { lineInk } from "../ui/linePalette.js";

// 线色给样式用：方块、圆点、路用原色，当字色时用深一档的
export const lineVars = (line) => ({ "--lp-color": line.color, "--lp-ink": lineInk(line.color) });
