// 聊天框里的「/名字」：哪几段是、正打到哪、挑中了放进去什么。全是纯函数。

const EDGE = "\\s，。；！？、：,;!?";
const OPEN = "（(「『“\"…—"; // 前面还可以是这些
const CLOSE = "）)」』”\".…—"; // 后面还可以是这些
const HAN = "\\p{Script=Han}"; // 中文不打空格，汉字后面紧跟着打「/」也算
// 输入法全角时打出来的是「／」；有的输入法按「/」键出来的是「、」，只认句首和空格后面的，别的是顿号
const SLASH = new RegExp(`(?:^|[${EDGE}${OPEN}]|(${HAN}))[/／]([^/／\\n]*)$`, "u");
const COMMA = /(?:^|\s)、([^/／、\n]*)$/;
const REST = new RegExp(`^[^/／${EDGE}${OPEN}${CLOSE}]*`);
const escaped = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// 一句话拆成几段 [{ text, name }]：name 不空的那段是「/名字」。差一个字就不算；名字互相包含时取长的
export function split(text, names) {
  if (!names.length || !/[/／]/.test(text)) return text ? [{ text, name: "" }] : [];
  const any = [...names].sort((a, b) => b.length - a.length).map(escaped).join("|");
  const words = new RegExp(`(?<=^|[${EDGE}${OPEN}${HAN}])[/／](${any})(?=$|[${EDGE}${CLOSE}])`, "gu");
  const out = [];
  let from = 0;
  const plain = (to) => to > from && out.push({ text: text.slice(from, to), name: "" });
  for (const m of text.matchAll(words)) {
    plain(m.index);
    out.push({ text: m[0], name: m[1] });
    from = m.index + m[0].length;
  }
  plain(text.length);
  return out;
}

// 这句话指定了哪几个 [{ id, name }]，一个只算一次
export function chosenIn(text, skills) {
  const said = new Set(split(text, skills.map((x) => x.name)).map((x) => x.name));
  return skills.filter((x) => said.has(x.name)).map(({ id, name }) => ({ id, name }));
}

// 光标前面正打着的「/…」{ from 从第几个字起, word 斜杠后面的字, loose 多半不是在叫 Skill（他/她、顿号），只有对得上名字才算 }；不在打、名字已经打全了是 null
export function slashAt(text, caret, names) {
  const before = text.slice(0, caret);
  const slash = SLASH.exec(before);
  const word = slash ? slash[2] : COMMA.exec(before)?.[1];
  if (word === undefined) return null;
  if (/\s/.test(word) && !names.some((x) => x.startsWith(word))) return null; // 名字里可以有空格，别的话里的不算
  if (names.includes(word) && !names.some((x) => x !== word && x.startsWith(word))) return null;
  return { from: caret - word.length - 1, word, loose: !slash || !!slash[1] };
}

// 能选的几个：名字一字不差的最前，再是以它开头的、名字里有它的、「什么时候用」里有它的（loose 时不看这一样）
export function matching(skills, { word, loose }) {
  const wanted = word.toLowerCase();
  function rank({ name, when }) {
    const own = name.toLowerCase();
    if (own === wanted) return 0;
    if (own.startsWith(wanted)) return 1;
    if (own.includes(wanted)) return 2;
    return !loose && when.toLowerCase().includes(wanted) ? 3 : 4;
  }
  return skills.map((x) => [rank(x), x]).filter(([n]) => n < 4).sort(([a], [b]) => a - b).map(([, x]) => x);
}

// 挑中 name：把从 from 到 to 的字换成 text。光标在一个打坏了的名字中间时，后面剩的半截一起换掉
export function put(text, { from }, caret, name) {
  const rest = text.slice(caret);
  const [half] = REST.exec(rest);
  const after = half && name.endsWith(half) ? caret + half.length : caret;
  return { from, to: text[after] === " " ? after + 1 : after, text: `/${name} ` };
}
