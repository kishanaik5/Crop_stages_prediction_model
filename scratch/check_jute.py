import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv('.env')

async def main():
    dsn = f"postgresql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT', '5432')}/{os.getenv('DB_NAME')}"
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch("SELECT * FROM crop_stage_knowledge WHERE crop_name ILIKE '%Jute%' LIMIT 5")
        if not rows:
            print("No Jute rows in crop_stage_knowledge")
        for r in rows:
            print(dict(r))
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
