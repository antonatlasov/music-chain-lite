from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy import Column, Integer, String, JSON, Boolean
from sqlalchemy import select
import json
import time

# Подключаемся к локальному файлу базы данных music_bot.db
DATABASE_URL = "sqlite+aiosqlite:///music_bot.db"

# Создаем асинхронный движок
engine = create_async_engine(DATABASE_URL, echo=False)

# Фабрика сессий для работы с БД
AsyncSessionLocal = sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False
)

Base = declarative_base()

# 🗄 Наша главная таблица пользователя
class UserProfile(Base):
    __tablename__ = "users"

    user_id = Column(Integer, primary_key=True, index=True)
    genre = Column(String, default="pop")
    use_bio = Column(Boolean, default=True) #  НОВОЕ: Тумблер биоритмов
    
    # Храним данные в формате JSON прямо в базе
    cloud_library = Column(JSON, default=dict)
    favorites = Column(JSON, default=list)  #  НОВОЕ: Избранные треки
    markov_genres = Column(JSON, default=dict)
    markov_artists = Column(JSON, default=dict)
    history = Column(JSON, default=list)

# Функция для создания таблиц при запуске
async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

# ==========================================
# 🛠 ФУНКЦИИ ДЛЯ РАБОТЫ С БАЗОЙ
# ==========================================

async def get_or_create_user(session: AsyncSession, user_id: int):
    """Ищет пользователя в базе, а если его нет — создает нового"""
    result = await session.execute(select(UserProfile).where(UserProfile.user_id == user_id))
    user = result.scalars().first()
    
    if not user:
        user = UserProfile(user_id=user_id)
        session.add(user)
        await session.commit()
        await session.refresh(user)
    return user

async def db_get_profile(user_id: int):
    """Получить профиль"""
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        #  Теперь отдаем и статус биоритмов
        return {
            "genre": user.genre, 
            "use_bio": user.use_bio, 
            "timezone_offset": 3
        }

async def db_save_profile(user_id: int, genre: str):
    """Сохранить профиль"""
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        user.genre = genre
        await session.commit()

async def db_get_lite_library(user_id: int):
    """Получить облачную библиотеку"""
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        if isinstance(user.cloud_library, str):
            return json.loads(user.cloud_library)
        return user.cloud_library or {}

async def db_add_to_lite_library(user_id: int, title: str, url: str):
    """Добавить трек в облако"""
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        
        lib = user.cloud_library or {}
        if isinstance(lib, str):
            lib = json.loads(lib)
            
        lib[title] = url
        user.cloud_library = lib
        await session.commit()

async def db_is_user_onboarded(user_id: int):
    """Проверяет, есть ли пользователь в базе"""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(UserProfile).where(UserProfile.user_id == user_id))
        return result.scalars().first() is not None
    
async def db_get_history(user_id: int):
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        if isinstance(user.history, str):
            return json.loads(user.history)
        return user.history or []

async def db_add_history(user_id: int, query: str, genre: str = "pop"):
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        hist = user.history or []
        if isinstance(hist, str): hist = json.loads(hist)
        
        hist.append({
            "query": query,
            "genre": genre,
            "timestamp": int(time.time())
        })
        user.history = hist[-50:] 
        await session.commit()

async def db_load_markov(user_id: int, is_artist: bool = False):
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        data = user.markov_artists if is_artist else user.markov_genres
        if isinstance(data, str):
            return json.loads(data)
        return data or {}

async def db_save_markov(user_id: int, data: dict, is_artist: bool = False):
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        if is_artist:
            user.markov_artists = data
        else:
            user.markov_genres = data
        await session.commit()

# ==========================================
#  ИЗБРАННОЕ И НАСТРОЙКИ (SQLAlchemy ORM)
# ==========================================

async def db_add_favorite(user_id: int, title: str, url: str):
    """Добавляет трек в Избранное (в формате JSON списка)"""
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        favs = user.favorites or []
        if isinstance(favs, str): favs = json.loads(favs)
        
        # Защита от дубликатов
        if not any(f.get("url") == url for f in favs):
            favs.append({"title": title, "url": url})
            user.favorites = favs
            await session.commit()

async def db_get_favorites(user_id: int):
    """Получает список любимых треков"""
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        favs = user.favorites or []
        if isinstance(favs, str): favs = json.loads(favs)
        return favs

async def db_toggle_biorhythm(user_id: int):
    """Включает/выключает привязку ко времени суток"""
    async with AsyncSessionLocal() as session:
        user = await get_or_create_user(session, user_id)
        
        # Переключаем статус
        new_state = not user.use_bio
        user.use_bio = new_state
        await session.commit()
        
        return new_state