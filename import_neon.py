"""Import a legacy users JSON or a directory of per-user files into Neon."""
import argparse
import json
import re
from pathlib import Path

from dotenv import load_dotenv
from psycopg.types.json import Json

import neon_storage


def normalized(data):
    if not isinstance(data, dict) or not isinstance(data.get("courses"), dict):
        raise ValueError("使用者資料缺少 courses 物件。")
    for field in ("pending", "flow"):
        if data.get(field) is not None and not isinstance(data[field], dict):
            raise ValueError("對話資料格式錯誤。")
    return {"pending": None, "flow": None, **data}


def records(source):
    if source.is_file():
        backup = json.loads(source.read_text(encoding='utf-8-sig'))
        for key, data in backup.get('hashed_users', {}).items():
            if not re.fullmatch('[0-9a-f]{64}', key):
                raise ValueError('Invalid hashed user key')
            yield key, normalized(data)
        users = backup['users']
        for user_id, data in users.items():
            yield neon_storage.user_key(user_id), normalized(data)
    elif source.is_dir():
        for path in sorted(source.glob("*.json")):
            if not re.fullmatch("[0-9a-f]{64}", path.stem):
                raise ValueError("來源資料夾必須只包含個別使用者的 JSON 檔。")
            yield path.stem, normalized(json.loads(path.read_text(encoding='utf-8-sig')))
    else:
        raise FileNotFoundError(source)


def import_users(source):
    neon_storage.initialize()
    count = 0
    with neon_storage.connect() as db:
        for key, data in records(source):
            db.execute("INSERT INTO line_users VALUES (%s, %s) ON CONFLICT DO NOTHING",
                       (key, Json(data)))
            stored, = db.execute("SELECT user_data FROM line_users WHERE user_key = %s",
                                 (key,)).fetchone()
            if stored != data:
                raise ValueError("資料與 Neon 既有紀錄不同，已取消本次匯入。")
            count += 1
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    load_dotenv()
    print("已核對使用者數量：", import_users(parser.parse_args().source))
