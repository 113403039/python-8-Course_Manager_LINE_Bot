"""Export a consistent Neon snapshot usable as local data/users.json."""
import argparse
import json
import os
import tempfile
from pathlib import Path

from dotenv import load_dotenv

import neon_storage


def export_users(destination):
    destination = Path(destination)
    with neon_storage.connect() as db:
        users = dict(db.execute("SELECT user_key,user_data FROM line_users"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=destination.parent,
                                     delete=False) as tmp:
        path = Path(tmp.name)
        try:
            json.dump({"users": {}, "hashed_users": users}, tmp, ensure_ascii=False, allow_nan=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.link(path, destination)
        finally:
            tmp.close()
            path.unlink(missing_ok=True)
    return len(users)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    load_dotenv()
    print("已匯出帳號數量：", export_users(parser.parse_args().destination))
