import asyncio
import asyncpg
import os
from dotenv import load_dotenv

load_dotenv('.env')

async def main():
    dsn = f"postgresql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT', '5432')}/{os.getenv('DB_NAME')}"
    conn = await asyncpg.connect(dsn)
    try:
        tables = await conn.fetch("SELECT table_name, table_schema FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog', 'information_schema')")
        for t in tables:
            print(f"Table: {t['table_schema']}.{t['table_name']}")
        
        # also try querying crops table directly just in case it exists in search path
        try:
            sample = await conn.fetch("SELECT * FROM crops LIMIT 5")
            print("\nCrops Table exists! Data:", [dict(s) for s in sample])
            cols = await conn.fetch("SELECT column_name, data_type FROM information_schema.columns WHERE table_name='crops'")
            print("\nCrops Columns:", [f"{c['column_name']} ({c['data_type']})" for c in cols])
        except Exception as e:
            print("\nNo crops table found directly:", e)
    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
