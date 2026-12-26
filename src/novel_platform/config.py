import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from platformdirs import user_config_path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    settings_file: Path  # 服务商、模型分配这些在页面里改的设置；全软件一份，所以不放在书的目录里
    check_chapter_end: bool = True  # 每章写完后让模型判断一次有没有写到计划章末；关掉就不多花这一次调用


def load_settings() -> Settings:
    load_dotenv()  # 读取项目根目录的 .env，不存在也不报错
    settings_dir = os.getenv("SETTINGS_DIR") or user_config_path("novel-platform", appauthor=False)
    return Settings(
        data_dir=Path(os.getenv("DATA_DIR", "data/novels")),
        settings_file=Path(settings_dir) / "app_settings.json",
        check_chapter_end=os.getenv("CHECK_CHAPTER_END", "1").strip().lower() not in ("0", "false", "off", "no"),
    )
