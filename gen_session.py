"""Optional: run locally to create SESSION_STRING for a helper user account."""
from pyrogram import Client

api_id = int(input("API_ID: ").strip())
api_hash = input("API_HASH: ").strip()
with Client("tmp", api_id=api_id, api_hash=api_hash, in_memory=True) as app:
    print("\nSESSION_STRING =", app.export_session_string())
