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


def load_settings() -> Settings:
    load_dotenv()  # 读取项目根目录的 .env，不存在也不报错
    return Settings(
        data_dir=Path(os.getenv("DATA_DIR", "data/novels")),
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", ""),
        deepseek_model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        llm_provider=os.getenv("LLM_PROVIDER", "deepseek"),
        google_api_key=os.getenv("GOOGLE_API_KEY", ""),
        google_model=os.getenv("GOOGLE_MODEL", ""),  # 不替用户定型号：型号名会过期
    )
