from fastapi import FastAPI, HTTPException
import json
from sqlalchemy import select

# Импортируем нашу новую базу данных!
from src.database import AsyncSessionLocal, UserProfile

app = FastAPI(title="MusicBot LITE API (n8n)")

@app.get("/api/user_data/{user_id}")
async def api_get_user_data(user_id: int):
    # Открываем асинхронную сессию с нашей базой SQLite
    async with AsyncSessionLocal() as session:
        # Ищем пользователя по ID
        result = await session.execute(select(UserProfile).where(UserProfile.user_id == user_id))
        user = result.scalars().first()
        
        if not user:
            raise HTTPException(status_code=404, detail=f"Пользователь {user_id} не найден в базе данных")
        
        # Утилита для безопасного чтения JSON-колонок
        def safe_json(data):
            if isinstance(data, str):
                try: return json.loads(data)
                except: return {}
            return data or {}

        # Отдаем идеальный JSON для n8n прямо из таблицы!
        return {
            "user_id": user.user_id,
            "profile": {"genre": user.genre},
            "cloud_library": safe_json(user.cloud_library),
            "history": safe_json(user.history),
            "markov_genres": safe_json(user.markov_genres),
            "markov_artists": safe_json(user.markov_artists)
        }