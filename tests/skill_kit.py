"""造 Skill 的测试共用的几样：一份 SKILL.md、一个压缩包、直接装上一个。"""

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


def install(svc, name: str = "听雪", when: str = "写打斗的时候", body: str = "", *, on=True, files=None) -> dict:
    """装上一个，正文里有「<名字>的全文」。"""
    found = reading.Found(name, when, body or f"{name}的全文", files=files or {})
    made = svc.skills.add(found, when)
    return svc.skills.turn(made["id"], on)
