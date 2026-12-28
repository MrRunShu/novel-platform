"""造 Skill 的测试共用的几样：一份 SKILL.md、一个压缩包、直接装上一个；直接调 ask 的测试用的空 offer。"""

import io
import zipfile

from novel_platform.userskills import reading


def main(name: str = "听雪", when: str = "写打斗的时候", body: str = "# 听雪\n\n一招一式都要有声音。") -> str:
    return f"---\nname: {name}\ndescription: {when}\n---\n{body}\n"


def pack(files: dict[str, str | bytes]) -> bytes:
    """{路径: 内容} 压成一个 .zip。"""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as box:
        for path, data in files.items():
            box.writestr(path, data)
    return out.getvalue()


def install(svc, name: str = "听雪", when: str = "写打斗的时候", body: str = "", *, on=True, files=None, use="") -> dict:
    """装上一个，正文里有「<名字>的全文」。"""
    found = reading.Found(name, when, body or f"{name}的全文", files=files or {}, use=use)
    made = svc.skills.add(found, when)
    return svc.skills.turn(made["id"], on)


class NoSkills:
    """一个 Skill 都没有时的 offer：不经过书，直接问要带 Skill 的提示词。"""

    used = taken = ()

    def section(self, role: str) -> str:
        return ""

    full = section

    def tools(self, role: str) -> list:
        return []

    def again(self) -> str:
        return ""

    cost = again
