from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from hibi.models import HibiData, create_default_data


def default_data_path() -> Path:
    env_dir = os.environ.get("HIBI_DATA_DIR")
    if env_dir:
        data_dir = Path(env_dir)
    else:
        data_dir = Path.home() / ".local" / "share" / "hibi"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "hibi_data.json"


class Storage:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or default_data_path()

    def load(self) -> HibiData:
        if not self.path.exists():
            data = create_default_data()
            self.save(data)
            return data
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return HibiData.from_dict(raw)
        except Exception:
            data = create_default_data()
            return data

    def save(self, data: HibiData) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def export_json(self, target: Path, data: HibiData) -> None:
        target.write_text(json.dumps(data.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
