import re
from src.database import db_add_history, db_get_history

def extract_artist(youtube_title):
    if not youtube_title: return "Unknown Artist"
    clean_title = re.sub(r'\(.*?\)|\[.*?\]', '', youtube_title).strip()
    if '-' in clean_title: artist = clean_title.split('-')[0].strip()
    elif '—' in clean_title: artist = clean_title.split('—')[0].strip()
    else: artist = clean_title 
    artist = re.sub(r'(?i)\bvevo\b|\btopic\b|\bofficial\b', '', artist).strip()
    if not artist or len(artist) < 2: return "Unknown Artist"
    return artist

async def add_user_preference(user_id, query, genre=None):
    """Асинхронная запись в историю SQLite"""
    await db_add_history(user_id, query, genre or "unknown")

async def get_user_preferences(user_id):
    """Асинхронное получение последнего запроса из SQLite"""
    hist = await db_get_history(user_id)
    if hist: return hist[-1].get("query")
    return None

async def get_recent_history(user_id, limit=3):
    """Асинхронное получение истории для графа вкусов"""
    hist = await db_get_history(user_id)
    recent = hist[-limit:] if hist else []
    genres = [item.get("genre") for item in recent if item.get("genre")]
    artists = [extract_artist(item.get("query", "")) for item in recent]
    return genres, artists