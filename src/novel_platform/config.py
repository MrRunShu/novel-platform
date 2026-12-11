import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    deepseek_api_key: str
    deepseek_model: str
    llm_provider: str
    google_api_key: str
    google_model: str
    check_chapter_end: bool = True  # 每章写完后让模型判断一次有没有写到计划章末；关掉就不多花这一次调用
    google_embed_model: str = ""  # 检索写作技巧用的向量模型（Google）；空着检索不可用，写作照常


def load_settings() -> Settings:
    load_dotenv()  # 读取项目根目录的 .env，不存在也不报错
    return Settings(
        data_dir=Path(os.getenv("DATA_DIR", "data/novels")),
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", ""),
        deepseek_model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        llm_provider=os.getenv("LLM_PROVIDER", "deepseek"),
        google_api_key=os.getenv("GOOGLE_API_KEY", ""),
        google_model=os.getenv("GOOGLE_MODEL", ""),  # 不替用户定型号：型号名会过期
        check_chapter_end=os.getenv("CHECK_CHAPTER_END", "1").strip().lower() not in ("0", "false", "off", "no"),
        google_embed_model=os.getenv("GOOGLE_EMBED_MODEL", "").strip(),  # 不替用户定型号：型号名会过期
    )
