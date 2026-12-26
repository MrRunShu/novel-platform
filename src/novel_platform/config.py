import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from platformdirs import user_config_path

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"  # 提示词、世界模板、写作技巧


@dataclass(frozen=True)
class Settings:
    data_dir: Path  # 没在设置里换过时用的
    settings_file: Path  # 服务商、模型分配这些在页面里改的设置；全软件一份，所以不放在书的目录里
    data_dir_fixed: bool = False  # 启动时写了 DATA_DIR：听它的，设置里存的不算


def load_settings() -> Settings:
    load_dotenv()  # 读取项目根目录的 .env，不存在也不报错
    settings_dir = os.getenv("SETTINGS_DIR") or user_config_path("novel-platform", appauthor=False)
    return Settings(
        data_dir=Path(os.getenv("DATA_DIR") or "data/novels"),
        settings_file=Path(settings_dir) / "app_settings.json",
        data_dir_fixed=bool(os.getenv("DATA_DIR")),
    )
