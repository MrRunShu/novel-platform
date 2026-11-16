// 派系文件的结构：前言（派系介绍）+ 若干 "## 人名" 小节；小节第一行可以是 "标签：a、b"。
// 规则和后端 storage/docs.py 的 split_doc / join_doc 保持一致，改一边要改另一边。
const TAG_LINE = /^标签[：:]/;
const TAG_SPLIT = /[、,，]/;

function trimBlankLines(lines) {
  let start = 0;
  let end = lines.length;
  while (start < end && !lines[start].trim()) start++;
  while (end > start && !lines[end - 1].trim()) end--;
  return lines.slice(start, end).join("\n");
}

function parsePerson(name, lines) {
  const first = lines.findIndex((l) => l.trim());
  let tags = [];
  if (first >= 0 && TAG_LINE.test(lines[first].trim())) {
    tags = lines[first].trim().replace(TAG_LINE, "").split(TAG_SPLIT).map((t) => t.trim()).filter(Boolean);
    lines = lines.slice(first + 1);
  }
  return { name, tags, body: trimBlankLines(lines) };
}

export function splitDoc(text) {
  const intro = [];
  const sections = [];
  for (const line of text.split(/\r\n|\r|\n/)) {
    if (line.startsWith("## ")) sections.push({ name: line.slice(3).trim(), lines: [] });
    else (sections.length ? sections.at(-1).lines : intro).push(line);
  }
  return { intro: trimBlankLines(intro), people: sections.map((s) => parsePerson(s.name, s.lines)) };
}

export function joinDoc(intro, people) {
  const blocks = intro.trim() ? [intro.replace(/^\n+|\n+$/g, "")] : [];
  for (const p of people) {
    let head = `## ${p.name}`;
    if (p.tags.length) head += "\n标签：" + p.tags.join("、");
    blocks.push(head + (p.body ? `\n\n${p.body}` : ""));
  }
  return blocks.length ? blocks.join("\n\n") + "\n" : "";
}

// 人物在编辑框里的原文，也是保存时发给后端的文本
export function personText(p) {
  return [p.tags.length ? "标签：" + p.tags.join("、") : "", p.body].filter(Boolean).join("\n\n");
}

export const hasH2Line = (text) => /^## /m.test(text);
