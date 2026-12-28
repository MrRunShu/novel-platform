// 装好的 Skill 怎么认、怎么找。全是纯函数。
import { SKILLS } from "../labels/skills.js";

const plain = (name) => name.trim().split(/\s+/).join(" ").toLowerCase();
// 叫这个名字的那一个，没有是 undefined。和后端认同名的办法一样：不分大小写、空格多少
export const named = (skills, name) => skills.find((x) => plain(x.name) === plain(name));

// 清单上现在该列哪几个：category 空是全部
export const listed = (skills, { category, word }) =>
  skills.filter((x) => (!category || x.category === category) && (x.name + x.when).toLowerCase().includes(word.trim().toLowerCase()));

// 一个 Skill 能选的分类：自带的，再是他自己建过的，「未分类」最后
export const choices = ({ builtin_categories: builtin, categories }) => [...builtin, ...categories.filter((x) => !builtin.includes(x) && x !== SKILLS.noCategory), SKILLS.noCategory];
