import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv('.env')

async def main():
    dsn = f"postgresql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT', '5432')}/{os.getenv('DB_NAME')}"
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch("SELECT * FROM prediction_jobs LIMIT 1")
        if rows:
            print(dict(rows[0]))
        else:
            print("No jobs found")
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
