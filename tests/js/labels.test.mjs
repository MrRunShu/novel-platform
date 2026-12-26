import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = fileURLToPath(new URL("../../frontend/js", import.meta.url));
const FROM_LABELS = /import\s*\{([^}]*)\}\s*from\s*"([^"]*labels(?:\.js|\/[^"]*))"/g;

// 一路点下去，碰到函数、文字、数组就停：再往下是它们自己的方法。
function look(value, keys) {
  for (const key of keys) {
    if (value === null || typeof value !== "object" || Array.isArray(value)) break;
    value = value[key];
  }
  return value;
}

test("页面上用到的每一处文字都写在 labels 里：漏了的话按钮会是空的", async () => {
  const missing = [];
  let seen = 0;
  for (const name of fs.readdirSync(ROOT, { recursive: true }).filter((f) => f.endsWith(".js"))) {
    const file = path.join(ROOT, name);
    const code = fs.readFileSync(file, "utf8");
    for (const [, names, from] of code.matchAll(FROM_LABELS)) {
      const labels = await import(pathToFileURL(path.resolve(path.dirname(file), from)));
      for (const [given, local = given] of names.split(",").map((x) => x.trim().split(/\s+as\s+/))) {
        if (typeof labels[given] !== "object") continue;
        for (const [whole, keys] of code.matchAll(new RegExp(`(?<![\\w.$])${local}((?:\\.[a-zA-Z_]\\w*)+)`, "g"))) {
          seen++;
          if (look(labels[given], keys.slice(1).split(".")) === undefined) missing.push(`${name}: ${whole}`);
        }
      }
    }
  }
  assert.ok(seen > 1000, `只查到 ${seen} 处，多半是没认出引入的写法`);
  assert.deepEqual(missing, []);
});
