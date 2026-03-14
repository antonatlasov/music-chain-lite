import asyncio
import os
import html
import random
import re
import urllib.parse
import json
import concurrent.futures

import aiohttp
from dotenv import load_dotenv
from mutagen.id3 import ID3, APIC, TIT2, TPE1, TCON, error
from src.web_admin import start_web_admin, add_log

from aiogram import Bot, Dispatcher, F, BaseMiddleware
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, 
    FSInputFile, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove, 
    URLInputFile, InlineQuery, InlineQueryResultArticle, InputTextMessageContent,
    BufferedInputFile
)
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.enums import ChatAction
from aiogram.client.session.aiohttp import AiohttpSession

#  НАШИ МОДУЛИ
from src.external_apis import fetch_genius_data, fetch_tadb_bio
from src.aura_gen import generate_aura_image
from src.database import (
    init_db, db_is_user_onboarded, db_get_profile, db_save_profile, 
    db_get_lite_library, db_add_to_lite_library, db_load_markov,
    db_add_favorite, db_get_favorites, db_toggle_biorhythm
)
from src.youtube_parser import search_tracks_on_youtube, download_track_by_url
from src.user_db import add_user_preference, get_user_preferences, get_recent_history, extract_artist
from src.lastfm_api import get_track_genre, get_track_by_genre, get_similar_artist
from src.markov_db import record_user_transition, get_next_user_genre, load_user_markov, save_user_markov, record_artist_transition, get_next_artist

# ==========================================
#  КОНФИГ И СТАРТ
# ==========================================
load_dotenv()
BOT_PASSWORD = os.getenv("BOT_PASSWORD")
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("❌ Токен бота не найден! Проверь файл .env")

BASE_MUSIC_DIR = "user_data_lite" 
os.makedirs(BASE_MUSIC_DIR, exist_ok=True)

session = AiohttpSession(timeout=300)
bot = Bot(token=BOT_TOKEN, session=session)
dp = Dispatcher()

# Глобальные переменные и кэш
ACTIVE_TASKS = set()
LAST_PLAYED = {} 
discovery_sessions = {}
http_session = None
COVER_CACHE = {}
LYRICS_CACHE = {}

# ==========================================
#  MIDDLEWARE (ФЕЙС-КОНТРОЛЬ)
# ==========================================
AUTH_FILE = "auth_users.json"
AUTHORIZED_USERS = set()

if os.path.exists(AUTH_FILE):
    with open(AUTH_FILE, "r") as f:
        AUTHORIZED_USERS = set(json.load(f))

def save_auth():
    with open(AUTH_FILE, "w") as f:
        json.dump(list(AUTHORIZED_USERS), f)

class AuthMiddleware(BaseMiddleware):
    """Жесткий фейс-контроль для студии"""
    async def __call__(self, handler, event, data):
        if not BOT_PASSWORD: return await handler(event, data)
        user_id = event.from_user.id
        if user_id in AUTHORIZED_USERS: return await handler(event, data)
            
        if isinstance(event, Message):
            if event.text == BOT_PASSWORD:
                AUTHORIZED_USERS.add(user_id)
                save_auth()
                await event.answer(" <b>Доступ в revro music  разрешен!</b>\nНажми /start", parse_mode="HTML")
                return
            else:
                await event.answer("<b>Бот приватный.</b>\nВведите пароль для доступа:", parse_mode="HTML")
                return
        elif isinstance(event, CallbackQuery):
            await event.answer("Доступ закрыт.", show_alert=True)
            return

dp.message.middleware(AuthMiddleware())
dp.callback_query.middleware(AuthMiddleware())

# ==========================================
#  СОСТОЯНИЯ (FSM)
# ==========================================
class Onboarding(StatesGroup):
    waiting_for_genre = State()
    waiting_for_song = State() 
class DNAEdit(StatesGroup):
    waiting_for_track = State()
class WeatherState(StatesGroup):
    waiting_for_location = State()

# ==========================================
# 🛠 УТИЛИТЫ (DRY)
# ==========================================

def clean_yt_title(raw_title):
    """Агрессивная чистка мусора Ютуба для точного анализа жанров"""
    # 1. Вырезаем всё внутри круглых и квадратных скобок (Official Video, Lyrics и т.д.)
    clean = re.sub(r'[\(\[].*?[\)\]]', '', raw_title)
    # 2. Безжалостно отрезаем фиты и лишние приписки (ft. Drake, feat. The Weeknd)
    clean = re.sub(r'\s+(ft\.|feat\.|prod\.).*', '', clean, flags=re.IGNORECASE)
    # 3. Чистим слипшиеся пробелы и висящие тире по краям
    clean = re.sub(r'\s+', ' ', clean).strip(' -')
    return clean

async def safe_delete(msg: Message):
    """Безопасное удаление сообщения без спама ошибок в консоль"""
    try:
        if msg: await msg.delete()
    except: pass

async def safe_answer(callback: CallbackQuery, text: str = None, show_alert: bool = False):
    try:
        if text: await callback.answer(text, show_alert=show_alert)
        else: await callback.answer()
    except: pass

async def safe_edit(msg: Message, text: str, markup=None, **kwargs) -> Message:
    parse_mode = kwargs.get("parse_mode", "HTML") 
    try:
        if markup: await msg.edit_text(text, reply_markup=markup, parse_mode=parse_mode)
        else: await msg.edit_text(text, parse_mode=parse_mode)
        return msg
    except Exception as e:
        if "message is not modified" in str(e).lower(): return msg
        await safe_delete(msg)
        if markup: return await msg.answer(text, reply_markup=markup, parse_mode=parse_mode)
        else: return await msg.answer(text, parse_mode=parse_mode)

def get_user_dir(user_id):
    user_dir = os.path.join(BASE_MUSIC_DIR, str(user_id))
    os.makedirs(user_dir, exist_ok=True)
    return user_dir

def manage_cache(cache_dict, key, value, limit=1000):
    if len(cache_dict) >= limit: cache_dict.pop(next(iter(cache_dict)))
    cache_dict[key] = value

# ==========================================
# 🌐 ИНТЕРНЕТ API
# ==========================================
async def fetch_deezer_cover(song_name):
    cache_key = song_name.lower().strip()
    if cache_key in COVER_CACHE: return COVER_CACHE[cache_key]
    clean_name = re.sub(r'\(.*?\)|\[.*?\]', '', song_name).strip()
    url = f"https://api.deezer.com/search?q={urllib.parse.quote(clean_name)}"
    try:
        async with http_session.get(url, timeout=7) as resp:
            data = await resp.json()
            if data.get('data'):
                cover_url = data['data'][0]['album']['cover_medium']
                manage_cache(COVER_CACHE, cache_key, cover_url)
                return cover_url 
    except: pass
    return None

async def fetch_lyrics(song_name):
    cache_key = song_name.lower().strip()
    if cache_key in LYRICS_CACHE: return LYRICS_CACHE[cache_key]
    clean_name = re.sub(r'\(.*?\)|\[.*?\]', '', song_name).strip()
    url = f"https://lrclib.net/api/search?q={urllib.parse.quote(clean_name)}"
    try:
        async with http_session.get(url, timeout=5) as resp:
            data = await resp.json()
            if data and len(data) > 0:
                lyrics = data[0].get('plainLyrics')
                manage_cache(LYRICS_CACHE, cache_key, lyrics)
                return lyrics
    except: pass
    return None

async def get_coordinates_by_city(city_name):
    url = f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(city_name)}&count=1&language=ru&format=json"
    try:
        async with http_session.get(url, timeout=5) as resp:
            data = await resp.json()
            if data.get("results"):
                return data["results"][0]["latitude"], data["results"][0]["longitude"], data["results"][0]["name"]
    except: pass
    return None, None, None

async def get_live_radio(tag):
    url = f"https://de1.api.radio-browser.info/json/stations/search?limit=10&tag={urllib.parse.quote(tag)}&hidebroken=true&order=clickcount&reverse=true"
    try:
        async with http_session.get(url, timeout=5) as resp:
            data = await resp.json()
            if data:
                station = random.choice(data[:5])
                return station['name'], station['url_resolved']
    except: pass
    return None, None

async def get_weather_vibe(lat, lon, user_id):
    url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true"
    try:
        db = await load_user_markov(user_id, is_artist=False)
        user_genres = [g for g in db.keys() if "|" not in g and g not in ("start", "ROOT", "_BANNED_")]
        if not user_genres:
            profile = await db_get_profile(user_id)
            user_genres = [profile.get("genre", "pop")]

        async with http_session.get(url, timeout=5) as resp:
            data = await resp.json()
            code = data['current_weather']['weathercode']
            temp = data['current_weather']['temperature']
                
        if code in [0, 1]: vibe_pool, vibe_text = ["house", "pop", "dance", "synthwave"], f"☀️ За окном ЯСНО ({temp}°C)."
        elif code in [45, 48]: vibe_pool, vibe_text = ["ambient", "witch_house", "darkwave"], f"🌫 Густой ТУМАН ({temp}°C)."
        elif code in [51,53,55,61,63,65,80,81,82]: vibe_pool, vibe_text = ["lo-fi", "jazz", "emo_rap", "sad"], f"🌧 Идет ДОЖДЬ ({temp}°C)."
        elif code in [71,73,75,85,86]: vibe_pool, vibe_text = ["post_rock", "ambient", "black_metal"], f"❄️ Падает СНЕГ ({temp}°C)."
        elif code in [95,96,99]: vibe_pool, vibe_text = ["metal", "phonk", "trap"], f"⚡️ ГРОЗА! ({temp}°C)."
        else: vibe_pool, vibe_text = ["chillout", "pop", "lo-fi"], f"☁️ Погода: {temp}°C."

        matches = list(set(user_genres) & set(vibe_pool))
        if matches:
            chosen_genre = random.choice(matches)
            vibe_text += f" Из твоих вкусов: <b>{chosen_genre.upper()}</b>!"
        else:
            chosen_genre = random.choice(vibe_pool[:3])
            vibe_text += f" Включаю: <b>{chosen_genre.upper()}</b>!"
            
        return chosen_genre, vibe_text
    except Exception: return "pop", "Включаю попсу."

async def safe_download(url, user_dir, timeout=300):
    try:
        return await asyncio.wait_for(asyncio.to_thread(download_track_by_url, url, user_dir), timeout=timeout)
    except asyncio.TimeoutError:
        print(f" [ТАЙМАУТ] YouTube завис при скачивании: {url}")
        return False, None
    except Exception as e:
        print(f"❌ [ОШИБКА] Сбой при скачивании: {e}")
        return False, None

def write_id3_tags_sync(file_path, title, artist, genre, cover_bytes):
    try: tags = ID3(file_path)
    except error: tags = ID3()
        
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(TCON(encoding=3, text=genre))
    
    if cover_bytes:
        tags.add(APIC(encoding=3, mime='image/jpeg', type=3, desc='Cover', data=cover_bytes))
    tags.save(file_path)

async def upload_and_delete(chat_id, file_path, title, wait_msg, extra_keyboard=None, artist=None, genre=None, url=None):
    uploading = True
    async def animate():
        frames = ["[⬜️⬜️⬜️⬜️⬜️]", "[🟩⬜️⬜️⬜️⬜️]", "[🟩🟩⬜️⬜️⬜️]", "[🟩🟩🟩⬜️⬜️]", "[🟩🟩🟩🟩⬜️]", "[🟩🟩🟩🟩🟩]"]
        i = 0
        while uploading:
            try: await wait_msg.edit_text(f" <b>Отправка...</b>\n{frames[i % len(frames)]}", parse_mode="HTML")
            except: pass
            i += 1
            await asyncio.sleep(1.2)
            
    anim_task = asyncio.create_task(animate())
    try:
        kb_rows = []
        if artist and genre:
            safe_artist, safe_genre = re.sub(r'\W+', '', artist)[:15] or "unk", re.sub(r'\W+', '', genre)[:10] or "pop"
            kb_rows.append([InlineKeyboardButton(text="👍", callback_data=f"rate_like_{safe_genre}_{safe_artist}"), InlineKeyboardButton(text="👎", callback_data=f"rate_dislike_{safe_genre}_{safe_artist}")])
            
        safe_title = title[:30] 
        safe_artist = artist[:30] if artist else "Unknown"
        
        kb_rows.append([
            InlineKeyboardButton(text="📜 Текст", callback_data=f"g_lyr_{safe_title}"),
            InlineKeyboardButton(text=" Кто это?", callback_data=f"bio_{safe_artist}")
        ])
        
        kb_rows.append([InlineKeyboardButton(text=" Остановить поток", callback_data="stop_stream")])

        if url:
            LAST_PLAYED[chat_id] = {"title": title, "url": url}
            kb_rows.append([InlineKeyboardButton(text=" В избранное", callback_data="save_favorite")])
            
        cover_url = await fetch_deezer_cover(title)
        thumb = URLInputFile(cover_url) if cover_url else None
        
        await bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)
        await bot.send_audio(chat_id=chat_id, audio=FSInputFile(file_path), title=title, thumbnail=thumb, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))
        
        if extra_keyboard: await bot.send_message(chat_id, "🎧 <b>Главное меню:</b>", reply_markup=extra_keyboard, parse_mode="HTML")
    finally:
        uploading = False
        anim_task.cancel()
        await safe_delete(wait_msg)
        if os.path.exists(file_path):
            try: os.remove(file_path)
            except: pass

# ==========================================
# 📱 UI: МНОГОУРОВНЕВОЕ МЕНЮ (ПАПКИ)
# ==========================================
def get_main_menu():
    """Корень интерфейса (3 папки)"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎧 Плеер", callback_data="nav_player"),
         InlineKeyboardButton(text="🎬 Студия", callback_data="nav_studio")],
        [InlineKeyboardButton(text=" Мой профиль", callback_data="nav_profile")]
    ])

def get_player_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=" Мой поток", callback_data="my_stream"),
         InlineKeyboardButton(text=" Дискавери", callback_data="discovery_menu")],
        [InlineKeyboardButton(text=" Любимые", callback_data="play_favorites"),
         InlineKeyboardButton(text=" Библиотека", callback_data="libpage_0")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="cancel_action")]
    ])

def get_studio_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=" Машина Времени", callback_data="time_machine_menu")],
        [InlineKeyboardButton(text="📻 Радио", callback_data="live_radio"),
         InlineKeyboardButton(text=" Погода", callback_data="weather_dj")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="cancel_action")]
    ])

def get_profile_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔮 Моя Аура", callback_data="show_aura"),
         InlineKeyboardButton(text="🕸 Нейро-Граф", callback_data="visualize_markov")],
        [InlineKeyboardButton(text=" Биоритмы", callback_data="toggle_biorhythm")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="cancel_action")]
    ])

# Навигация по папкам
@dp.callback_query(F.data == "nav_player")
async def nav_player(callback: CallbackQuery):
    await safe_edit(callback.message, "🎧 <b>Плеер:</b> Выбери режим воспроизведения", get_player_menu())

@dp.callback_query(F.data == "nav_studio")
async def nav_studio(callback: CallbackQuery):
    await safe_edit(callback.message, "🎬 <b>Студия:</b> Инструменты для киноделов", get_studio_menu())

@dp.callback_query(F.data == "nav_profile")
async def nav_profile(callback: CallbackQuery):
    await safe_edit(callback.message, " <b>Твой Профиль:</b> Управление вкусами", get_profile_menu())

@dp.callback_query(F.data == "cancel_action")
async def cancel_action(callback: CallbackQuery, state: FSMContext):
    await safe_answer(callback)
    await state.clear()
    await safe_edit(callback.message, "🎧 <b>Главное меню:</b>\n<i>Просто напиши название песни для поиска!</i>", get_main_menu())

# # ==========================================
#  БАЗОВЫЕ КОМАНДЫ И ONBOARDING
# ==========================================
@dp.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if not await db_is_user_onboarded(user_id):
        #  Роскошный выбор жанров (как в Spotify)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎸 Рок / Альтернатива", callback_data="genre_rock"), 
             InlineKeyboardButton(text="🎛 Электроника", callback_data="genre_electronic")],
            [InlineKeyboardButton(text="🎤 Хип-Хоп / Рэп", callback_data="genre_hip-hop"), 
             InlineKeyboardButton(text="🌟 Поп-музыка", callback_data="genre_pop")],
            [InlineKeyboardButton(text="🦇 Phonk / Дарк", callback_data="genre_phonk"), 
             InlineKeyboardButton(text="☕️ Lo-Fi / Чилл", callback_data="genre_lo-fi")],
            [InlineKeyboardButton(text="🎷 Джаз / Блюз", callback_data="genre_jazz"), 
             InlineKeyboardButton(text="🤘 Метал", callback_data="genre_metal")],
            [InlineKeyboardButton(text="🪩 Диско / Данс", callback_data="genre_dance"),
             InlineKeyboardButton(text="🎻 Классика", callback_data="genre_classical")]
        ])
        await message.answer("🎧 <b>Добро пожаловать в revro music!</b>\nВыбери свой базовый жанр:", reply_markup=kb, parse_mode="HTML")
        return await state.set_state(Onboarding.waiting_for_genre)
        
    await message.answer("🎧 Жду команд!\n<i>Напиши название трека для поиска!</i>", reply_markup=get_main_menu(), parse_mode="HTML")

@dp.message(Command("reset"))
async def cmd_reset(message: Message, state: FSMContext):
    ACTIVE_TASKS.discard(message.from_user.id)
    await state.clear()
    await message.answer(" <b>Перезагрузка!</b> Бот снова готов к работе.", reply_markup=get_main_menu(), parse_mode="HTML")

@dp.callback_query(Onboarding.waiting_for_genre, F.data.startswith("genre_"))
async def process_genre(callback: CallbackQuery, state: FSMContext):
    await safe_answer(callback)
    genre = callback.data.split("_")[1]
    await db_save_profile(callback.from_user.id, genre)
    
    #  Просим сразу несколько треков для мощного старта
    text = (
        " Отличный выбор!\n\n"
        "Теперь давай обучим твою нейро-матрицу. <b>Напиши 3-5 твоих любимых артистов или треков через запятую.</b>\n\n"
        "<i>Пример: The Weeknd, Linkin Park, Скриптонит - Цепи, Daft Punk</i>"
    )
    await safe_edit(callback.message, text)
    await state.set_state(Onboarding.waiting_for_song)

@dp.message(Onboarding.waiting_for_song)
async def process_multiple_songs(message: Message, state: FSMContext):
    text = message.text.strip()
    user_id = message.from_user.id
    profile = await db_get_profile(user_id)
    chosen_macro = profile.get('genre', 'pop')
    
    # Разбиваем сообщение по запятым или переносам строк
    items = [x.strip() for x in re.split(r'[,\n]', text) if x.strip()]
    
    if not items:
        return await message.answer("❌ Напиши хотя бы одного артиста или трек.")
        
    wait_msg = await message.answer(f" Вливаю <b>{len(items)}</b> элементов в твою ДНК. Это займет пару секунд...")
    
    # Ограничиваем до 5 элементов, чтобы не заблочить бота
    items = items[:5]
    added_count = 0
    
    #  Пакетное обучение (Multi-track training)
    for item in items:
        yt_results = await asyncio.to_thread(search_tracks_on_youtube, item, 1)
        if yt_results:
            clean_query = yt_results[0].get('title', item)
            next_genre = await get_track_genre(http_session, clean_query) or chosen_macro
            artist = extract_artist(clean_query)
            url = yt_results[0]['url']
            
            # Вшиваем каждый трек в матрицу Маркова
            await record_user_transition(user_id, "start", "start", next_genre)
            await record_artist_transition(user_id, "ROOT", artist)
            await add_user_preference(user_id, clean_query, genre=next_genre)
            
            # Добавляем в облако (без физического скачивания, чтобы было быстро)
            await db_add_to_lite_library(user_id, clean_query, url)
            added_count += 1
            
    await safe_delete(wait_msg)
    
    if added_count > 0:
        await message.answer(
            f" <b>Матрица вкусов заряжена!</b> (Усвоено: {added_count}/{len(items)})\n\n"
            f"Теперь бот знает твои вкусы. Выбирай режим и погнали:", 
            reply_markup=get_main_menu(), 
            parse_mode="HTML"
        )
        await state.clear()
    else:
        await message.answer("❌ Не смог распознать эти треки. Попробуй написать другие (например, 'Eminem, Queen'):")

# ==========================================
#  УПРАВЛЕНИЕ ПОТОКОМ И ЛАЙКИ
# ==========================================
@dp.callback_query(F.data == "stop_stream")
async def process_stop_stream(callback: CallbackQuery):
    user_id = callback.from_user.id
    if user_id in ACTIVE_TASKS: ACTIVE_TASKS.discard(user_id)
    if user_id in discovery_sessions: del discovery_sessions[user_id]
        
    await safe_answer(callback, " Поток остановлен!", show_alert=True)
    try:
        old_kb = callback.message.reply_markup.inline_keyboard
        new_kb = [row for row in old_kb if not any("" in btn.text for btn in row)]
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=new_kb))
    except Exception: pass
        
    await bot.send_message(callback.message.chat.id, "🎧 <b>Поток остановлен.</b> Что будем слушать дальше?", reply_markup=get_main_menu(), parse_mode="HTML")

@dp.callback_query(F.data.startswith("rate_"))
async def process_rating(callback: CallbackQuery):
    parts = callback.data.split("_")
    action, genre, artist = parts[1], parts[2], parts[3]
    user_id = callback.from_user.id
    if action == "like":
        await record_artist_transition(user_id, "ROOT", artist)
        await record_user_transition(user_id, "start", "start", genre)
        await safe_answer(callback, " Кайф! Запомнил этот вайб.")
    elif action == "dislike":
        db_art = await load_user_markov(user_id, True)
        for src in list(db_art.keys()):
            if artist in db_art[src]: db_art[src][artist] = max(1, db_art[src][artist] // 3)
        await save_user_markov(user_id, db_art, True)
        db_gen = await load_user_markov(user_id, False)
        for src in list(db_gen.keys()):
            if genre in db_gen[src]: db_gen[src][genre] = max(1, db_gen[src][genre] // 3)
        await save_user_markov(user_id, db_gen, False)
        await safe_answer(callback, "🗑 Понял! Выкидываю это из рекомендаций.")

    try:
        old_kb = callback.message.reply_markup.inline_keyboard
        new_kb = [row for row in old_kb if not any("👍" in btn.text for btn in row)]
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=new_kb))
    except: pass

@dp.callback_query(F.data == "save_favorite")
async def save_to_favorite(callback: CallbackQuery):
    user_id = callback.from_user.id
    track_data = LAST_PLAYED.get(callback.message.chat.id)
    
    if not track_data: return await safe_answer(callback, "❌ Трек устарел", show_alert=True)
        
    await db_add_favorite(user_id, track_data["title"], track_data["url"])
    await safe_answer(callback, " Трек добавлен в Избранное!", show_alert=True)
    
    try:
        old_kb = callback.message.reply_markup.inline_keyboard
        new_kb = [row for row in old_kb if not any("" in btn.text for btn in row)]
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=new_kb))
    except: pass

@dp.callback_query(F.data == "toggle_biorhythm")
async def toggle_bio(callback: CallbackQuery):
    new_state = await db_toggle_biorhythm(callback.from_user.id)
    status = "ВКЛЮЧЕНЫ 🕒" if new_state else "ОТКЛЮЧЕНЫ 🚫"
    await safe_answer(callback, f"Биоритмы {status}", show_alert=True)

# ==========================================
#  GENIUS И THE AUDIO DB
# ==========================================
@dp.callback_query(F.data.startswith("g_lyr_"))
async def process_genius_lyrics(callback: CallbackQuery):
    song_name = callback.data[len("g_lyr_"):]
    await safe_answer(callback, "🧠 Ищу текст на Genius...")
    
    lyrics = await fetch_genius_data(http_session, song_name)
    if not lyrics: lyrics = await fetch_lyrics(song_name)
        
    if not lyrics:
        return await bot.send_message(callback.message.chat.id, f"❌ Текст для <b>{html.escape(song_name)}</b> не найден.", parse_mode="HTML")
        
    safe_lyrics = lyrics[:4000] + "\n..." if len(lyrics) > 4000 else lyrics
    await bot.send_message(callback.message.chat.id, f"📜 <b>{html.escape(song_name)}</b>\n\n{safe_lyrics}", parse_mode="HTML")

@dp.callback_query(F.data.startswith("bio_"))
async def process_artist_bio(callback: CallbackQuery):
    artist_name = callback.data[len("bio_"):]
    await safe_answer(callback, " Листаю архивы TheAudioDB...")
    
    bio, thumb_url = await fetch_tadb_bio(http_session, artist_name)
    if not bio: return await safe_answer(callback, f"❌ Биография {artist_name} не найдена.", show_alert=True)
        
    safe_bio = bio[:900] + "...\n\n<i>Источник: TheAudioDB</i>" if len(bio) > 900 else bio + "\n\n<i>Источник: TheAudioDB</i>"
    try:
        if thumb_url: await bot.send_photo(callback.message.chat.id, photo=thumb_url, caption=f" <b>{html.escape(artist_name)}</b>\n\n{safe_bio}", parse_mode="HTML")
        else: await bot.send_message(callback.message.chat.id, f" <b>{html.escape(artist_name)}</b>\n\n{safe_bio}", parse_mode="HTML")
    except Exception as e: print(f"Ошибка отправки био: {e}")

# ==========================================
#  СТУДИЯ: ПОГОДА И РАДИО
# ==========================================
@dp.callback_query(F.data == "weather_dj")
async def process_weather_button(callback: CallbackQuery, state: FSMContext):
    await safe_answer(callback)
    loc_kb = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="📍 Поделиться геопозицией", request_location=True)]], resize_keyboard=True, one_time_keyboard=True)
    await bot.send_message(callback.message.chat.id, " <b>Погодный Диджей</b>\nОтправь геопозицию или напиши свой город:", reply_markup=loc_kb, parse_mode="HTML")
    await state.set_state(WeatherState.waiting_for_location)

@dp.message(WeatherState.waiting_for_location)
async def process_weather_dj_input(message: Message, state: FSMContext):
    user_id = message.from_user.id
    if user_id in ACTIVE_TASKS: return await message.answer(" Я занят!")
    
    lat, lon, location_name = None, None, "твоем районе"
    wait_msg = await message.answer(" Смотрю погоду...", reply_markup=ReplyKeyboardRemove())
    
    if message.location: lat, lon = message.location.latitude, message.location.longitude
    elif message.text:
        city = message.text.strip()
        await safe_edit(wait_msg, f" Ищу на карте: <b>{html.escape(city)}</b>...", parse_mode="HTML")
        lat, lon, loc_name = await get_coordinates_by_city(city)
        if lat and lon: location_name = loc_name
        else:
            await safe_edit(wait_msg, f"❌ Город не найден.", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Отмена", callback_data="cancel_action")]]))
            return await state.clear()
    else: return await message.answer("Отправь локацию или напиши название города.")
        
    ACTIVE_TASKS.add(user_id)
    await state.clear()
    
    genre, vibe_text = await get_weather_vibe(lat, lon, user_id)
    await safe_edit(wait_msg, f"📍 <b>{location_name}</b>\n{vibe_text}\n Ищу трек...", parse_mode="HTML")
    
    try:
        db_art = await load_user_markov(user_id, is_artist=True)
        query_target = await get_track_by_genre(http_session, genre, list(db_art.keys()))
        if not query_target: query_target = f"{genre.replace('_', ' ')} popular track"
            
        results = await asyncio.to_thread(search_tracks_on_youtube, query_target, 1)
        if results:
            title, url, user_dir = results[0]['title'], results[0]['url'], get_user_dir(user_id)
            await safe_edit(wait_msg, f"⬇️ Качаю {genre.upper()}: {html.escape(title)}...")
            success, path = await safe_download(url, user_dir)
            if success:
                await db_add_to_lite_library(user_id, title, url)
                await upload_and_delete(message.chat.id, path, title, wait_msg, get_main_menu(), extract_artist(title), genre, url=url)
                return
    finally: ACTIVE_TASKS.discard(user_id)
    await safe_edit(wait_msg, "❌ Ошибка.", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Меню", callback_data="cancel_action")]]))

@dp.callback_query(F.data == "live_radio")
async def process_radio_button(callback: CallbackQuery):
    await safe_answer(callback)
    kb = [[InlineKeyboardButton(text=f"📻 {g.title()} Радио", callback_data=f"playrad_{g}")] for g in ["synthwave", "lofi", "jazz", "house", "rock", "pop"]]
    kb.append([InlineKeyboardButton(text="🔙 Назад", callback_data="nav_studio")])
    await safe_edit(callback.message, "📻 <b>Интернет-радио:</b>", InlineKeyboardMarkup(inline_keyboard=kb))

@dp.callback_query(F.data.startswith("playrad_"))
async def play_radio(callback: CallbackQuery):
    tag = callback.data.split("_")[1]
    await safe_answer(callback, "📡 Подключаюсь...")
    name, url = await get_live_radio(tag)
    if url: await bot.send_message(callback.message.chat.id, f"📻 <b>{html.escape(name)}</b>\n({tag}):\n{url}", parse_mode="HTML", reply_markup=get_main_menu())
    else: await safe_answer(callback, "❌ Станции не найдены.", show_alert=True)

# ==========================================
#  СТУДИЯ: МАШИНА ВРЕМЕНИ
# ==========================================
@dp.callback_query(F.data == "time_machine_menu")
async def show_time_machine(callback: CallbackQuery):
    await safe_answer(callback)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🪩 80-е", callback_data="tm_1980"), InlineKeyboardButton(text="📼 90-е", callback_data="tm_1990")],
        [InlineKeyboardButton(text="💿 2000-е", callback_data="tm_2000"), InlineKeyboardButton(text="📱 2010-е", callback_data="tm_2010")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="nav_studio")]
    ])
    await safe_edit(callback.message, " <b>Машина Времени</b>\nНайду ретро-треки по твоим вкусам.", kb)

@dp.callback_query(F.data.startswith("tm_"))
async def process_time_machine(callback: CallbackQuery):
    user_id = callback.from_user.id
    if user_id in ACTIVE_TASKS: return await safe_answer(callback, " Я занят!", show_alert=True)
    
    decade = callback.data.split("_")[1]
    ACTIVE_TASKS.add(user_id)
    wait_msg = await callback.message.answer(f" Отправляемся в {decade}-е...")
    
    try:
        user_dir = get_user_dir(user_id)
        db = await load_user_markov(user_id, is_artist=False)
        user_genres = [g for g in db.keys() if "|" not in g and g not in ("start", "ROOT", "_BANNED_")]
        fav_genre = random.choice(user_genres) if user_genres else "pop"
        
        query_target = f"{fav_genre.replace('_', ' ')} {decade}s hit"
        await safe_edit(wait_msg, f" Ищу твой вайб в {decade}-х: <b>{fav_genre.upper()}</b>...")
        
        results = await asyncio.to_thread(search_tracks_on_youtube, query_target, 1)
        if results:
            title, url = results[0]['title'], results[0]['url']
            await safe_edit(wait_msg, f"⬇️ Качаю ретро-хит: {html.escape(title)}...")
            success, path = await safe_download(url, user_dir)
            
            if success:
                await db_add_to_lite_library(user_id, title, url)
                artist = extract_artist(title)
                genre = await get_track_genre(http_session, title) or fav_genre
                
                last_query = await get_user_preferences(user_id)
                if last_query:
                    last_genre = await get_track_genre(http_session, last_query) or "pop"
                    _, recent_artists = await get_recent_history(user_id, 2)
                    last_artist = recent_artists[-1] if recent_artists else "ROOT"
                    await record_user_transition(user_id, "start", last_genre, genre)
                    await record_artist_transition(user_id, last_artist, artist)
                await add_user_preference(user_id, title, genre=genre)

                cover_url = await fetch_deezer_cover(title)
                cover_bytes = None
                if cover_url:
                    try:
                        async with http_session.get(cover_url, timeout=5) as resp:
                            if resp.status == 200: cover_bytes = await resp.read()
                    except: pass
                await asyncio.to_thread(write_id3_tags_sync, path, title, artist, genre, cover_bytes)
                await upload_and_delete(callback.message.chat.id, path, title, wait_msg, get_main_menu(), artist, genre, url=url)
                return
        await safe_edit(wait_msg, "❌ Не смог найти трек.", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Меню", callback_data="cancel_action")]]))
    finally: ACTIVE_TASKS.discard(user_id)
    
# ==========================================
#  РУЧНОЙ ПОИСК И СКАЧИВАНИЕ
# ==========================================
@dp.message(StateFilter(None), F.text & ~F.text.startswith('/'))
async def process_search_request(message: Message, state: FSMContext):
    query = message.text.strip()
    user_id = message.from_user.id
    add_log(f"🔎 Юзер {user_id} ищет трек: {query}")
    if user_id in ACTIVE_TASKS: return await message.answer(" Я занят!")
        
    await bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    wait_msg = await message.answer(f"🔎 Ищу: <b>{html.escape(query)}</b>...", parse_mode="HTML")
    results = await asyncio.to_thread(search_tracks_on_youtube, query, 5) 
    if not results: return await safe_edit(wait_msg, "❌ Ничего не найдено.")

    cover_url = await fetch_deezer_cover(query)
    await state.update_data(search_results=results, query=query)
    keyboard = []
    for i, res in enumerate(results):
        title, duration = res.get('title', 'Неизвестно'), res.get('duration', 0)
        mins, secs = divmod(int(duration), 60)
        btn_text = f"🎵 {title[:30]}... ({mins}:{secs:02d})" if len(title) > 30 else f"🎵 {title} ({mins}:{secs:02d})"
        keyboard.append([InlineKeyboardButton(text=btn_text, callback_data=f"dl_{i}")])
        
    keyboard.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")])
    await safe_delete(wait_msg)
    
    if cover_url: await bot.send_photo(message.chat.id, photo=cover_url, caption=f"🔎 <b>Результаты: {html.escape(query)}</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard), parse_mode="HTML")
    else: await bot.send_message(message.chat.id, f"🔎 <b>Результаты: {html.escape(query)}</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard), parse_mode="HTML")

@dp.callback_query(F.data.startswith("dl_"))
async def process_download_choice(callback: CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    if user_id in ACTIVE_TASKS: return await safe_answer(callback, " Подожди!", show_alert=True)
        
    index = int(callback.data.split("_")[1])
    data = await state.get_data()
    results = data.get("search_results", [])
    if not results or index >= len(results):
        await safe_answer(callback, "❌ Устарело.", show_alert=True)
        await safe_delete(callback.message)
        return await state.clear()
        
    url, title = results[index].get('url'), results[index].get('title')
    ACTIVE_TASKS.add(user_id)
    await safe_answer(callback, " Начинаю загрузку...")
    await safe_delete(callback.message)
    wait_msg = await bot.send_message(callback.message.chat.id, f"⬇️ Качаю: <b>{html.escape(title)}</b>...", parse_mode="HTML")
    
    try:
        success, result_path = await safe_download(url, get_user_dir(user_id))
        if success:
            #  НОВАЯ ЛОГИКА ГЛУБОКОГО АНАЛИЗА
            await safe_edit(wait_msg, f" Анализирую ДНК трека: <b>{html.escape(title)}</b>...", parse_mode="HTML")
            
            # Пропускаем грязное название через фильтр!
            clean_title = clean_yt_title(title)
            
            # Ищем жанр и артиста по ИДЕАЛЬНО чистому названию
            genre = await get_track_genre(http_session, clean_title) or "pop"
            artist = extract_artist(clean_title)
            
            # Логируем в Web-Админку
            try:
                from src.web_admin import add_log
                add_log(f" ДНК Анализ: {artist} | Жанр: {genre.upper()}")
            except: pass
            
            # Достаем прошлые предпочтения
            last_query = await get_user_preferences(user_id)
            last_genre = await get_track_genre(http_session, last_query) if last_query else "start"
            _, recent_artists = await get_recent_history(user_id, 2)
            last_artist = recent_artists[-1] if recent_artists else "ROOT"
            
            #  ЖЕЛЕЗОБЕТОННО вшиваем связи в граф (даже если юзер новый)
            await record_user_transition(user_id, "start", last_genre, genre)
            await record_artist_transition(user_id, last_artist, artist)
            await add_user_preference(user_id, title, genre=genre)
            await db_add_to_lite_library(user_id, title, url)
            
            cover_url = await fetch_deezer_cover(title)
            cover_bytes = None
            if cover_url:
                try:
                    async with http_session.get(cover_url, timeout=5) as resp:
                        if resp.status == 200: cover_bytes = await resp.read()
                except: pass
            
            await asyncio.to_thread(write_id3_tags_sync, result_path, title, artist, genre, cover_bytes)
            await upload_and_delete(callback.message.chat.id, result_path, title, wait_msg, get_main_menu(), artist, genre, url=url)

        else: await safe_edit(wait_msg, f"❌ Ошибка.", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 В меню", callback_data="cancel_action")]]))
    finally:
        ACTIVE_TASKS.discard(user_id)
        await state.clear()

# ==========================================
#  ПЛЕЕР: ИЗБРАННОЕ И ПОТОК
# ==========================================
async def render_favorites_page(user_id, page=0):
    favs = await db_get_favorites(user_id)
    if not favs: return "Твое Избранное пока пусто! \nНажимай «В избранное» под треками, чтобы они появились здесь.", None
        
    ITEMS_PER_PAGE = 8
    total_pages = max(1, (len(favs) - 1) // ITEMS_PER_PAGE + 1)
    start, end = page * ITEMS_PER_PAGE, page * ITEMS_PER_PAGE + ITEMS_PER_PAGE
    
    text = f" <b>Твои Любимые Треки (Стр. {page+1}/{total_pages}):</b>"
    kb = [[InlineKeyboardButton(text=f" {t['title'][:35]}...", callback_data=f"getfav_{start+i}")] for i, t in enumerate(favs[start:end])]
    
    nav_row = []
    if page > 0: nav_row.append(InlineKeyboardButton(text="⬅️", callback_data=f"favpage_{page-1}"))
    nav_row.append(InlineKeyboardButton(text=f"📄 {page+1}/{total_pages}", callback_data="ignore"))
    if page < total_pages - 1: nav_row.append(InlineKeyboardButton(text="➡️", callback_data=f"favpage_{page+1}"))
    if len(nav_row) > 1: kb.append(nav_row)
    
    kb.append([InlineKeyboardButton(text="🔀 Включить случайный", callback_data="play_random_fav")])
    kb.append([InlineKeyboardButton(text="🔙 Назад", callback_data="nav_player")])
    return text, InlineKeyboardMarkup(inline_keyboard=kb)

@dp.callback_query(F.data == "play_favorites")
async def process_favorites_menu(callback: CallbackQuery):
    await safe_answer(callback)
    text, kb = await render_favorites_page(callback.from_user.id, 0) 
    await safe_edit(callback.message, text, kb)

@dp.callback_query(F.data.startswith("favpage_"))
async def process_fav_page(callback: CallbackQuery):
    await safe_answer(callback)
    text, kb = await render_favorites_page(callback.from_user.id, int(callback.data.split("_")[1]))
    await safe_edit(callback.message, text, kb)

@dp.callback_query(F.data.startswith("getfav_"))
async def process_get_specific_fav(callback: CallbackQuery):
    user_id = callback.from_user.id
    if user_id in ACTIVE_TASKS: return await safe_answer(callback, " Я занят!", show_alert=True)
    idx = int(callback.data.split("_")[1])
    favs = await db_get_favorites(user_id)
    if idx >= len(favs): return await safe_answer(callback, "❌ Трек не найден.", show_alert=True)
        
    track = favs[idx]
    ACTIVE_TASKS.add(user_id)
    await safe_answer(callback, " Загружаю трек...")
    wait_msg = await bot.send_message(callback.message.chat.id, f"⬇️ Качаю из Избранного: <b>{html.escape(track['title'])}</b>...", parse_mode="HTML")
    
    try:
        success, path = await safe_download(track['url'], get_user_dir(user_id))
        if success: await upload_and_delete(callback.message.chat.id, path, track['title'], wait_msg, get_main_menu(), url=track['url'])
        else: await safe_edit(wait_msg, "❌ Ошибка загрузки.")
    finally: ACTIVE_TASKS.discard(user_id)

@dp.callback_query(F.data == "play_random_fav")
async def process_random_fav(callback: CallbackQuery):
    user_id = callback.from_user.id
    if user_id in ACTIVE_TASKS: return await safe_answer(callback, " Я занят!", show_alert=True)
    
    favs = await db_get_favorites(user_id)
    if not favs: return await safe_answer(callback, "❌ Пусто!", show_alert=True)
        
    ACTIVE_TASKS.add(user_id)
    track = random.choice(favs)
    await safe_answer(callback, "🔀 Выбираю случайный...")
    wait_msg = await bot.send_message(callback.message.chat.id, f"⬇️ Качаю: <b>{html.escape(track['title'])}</b>...", parse_mode="HTML")
    
    try:
        success, path = await safe_download(track['url'], get_user_dir(user_id))
        if success: await upload_and_delete(callback.message.chat.id, path, track['title'], wait_msg, get_main_menu(), url=track['url'])
        else: await safe_edit(wait_msg, "❌ Ошибка загрузки.")
    finally: ACTIVE_TASKS.discard(user_id)

@dp.callback_query(F.data == "my_stream")
async def process_my_stream(callback: CallbackQuery):
    user_id = callback.from_user.id
    if user_id in ACTIVE_TASKS: return await safe_answer(callback, " Подожди...", show_alert=True)
        
    ACTIVE_TASKS.add(user_id)
    await safe_answer(callback, " Ловлю волну...")
    await send_next_stream_track(callback.message, user_id, 1)

#  НОВАЯ ФУНКЦИЯ ДЛЯ ПОТОКА (С защитой от сбоев)
async def send_next_stream_track(message: Message, user_id: int, attempt: int):
    if attempt > 3:
        ACTIVE_TASKS.discard(user_id)
        return await bot.send_message(message.chat.id, "❌ Не удалось найти подходящий трек. Попробуй еще раз.", reply_markup=get_player_menu())
        
    try:
        last_query = await get_user_preferences(user_id)
        current_genre = await get_track_genre(http_session, last_query) if last_query else "pop"
        recent_genres, recent_artists = await get_recent_history(user_id, 3)
        last_artist = recent_artists[-1] if recent_artists else None
        
        query_target, pred_mode, next_genre = None, "Жанры", current_genre
        rand_val = random.random()

        if last_artist and last_artist != "ROOT":
            if rand_val < 0.60:
                similar_artist = await get_similar_artist(http_session, last_artist) 
                if similar_artist: query_target, pred_mode = f"{similar_artist} official track", f"Радио: похожие на {last_artist}"
            elif rand_val < 0.85:
                next_genre = await get_next_user_genre(user_id, "start", current_genre, recent_genres)
                query_target = await get_track_by_genre(http_session, next_genre)
                pred_mode = "Ветка твоей ДНК"
            else:
                next_artist = await get_next_artist(user_id, last_artist)
                if next_artist: query_target, pred_mode = f"{next_artist} track", "Любимые артисты"

        if not query_target:
            next_genre = await get_next_user_genre(user_id, "start", current_genre, recent_genres)
            query_target = await get_track_by_genre(http_session, next_genre)
            pred_mode = "Биоритмы/ДНК"
            
        if not query_target: query_target = f"{next_genre.replace('_', ' ')} hit"
        
        wait_msg = await bot.send_message(message.chat.id, f" Поток: <b>{pred_mode}</b>\n Ищу трек... (Попытка {attempt}/3)", parse_mode="HTML")
        results = await asyncio.to_thread(search_tracks_on_youtube, query_target, 1)
        
        if results:
            title, url = results[0]['title'], results[0]['url']
            wait_msg = await safe_edit(wait_msg, f"⬇️ Качаю: {html.escape(title)}...")
            success, path = await safe_download(url, get_user_dir(user_id))
            
            if success:
                #  ГЛУБОКИЙ АНАЛИЗ И ЗАПИСЬ В ПОТОКЕ
                await safe_edit(wait_msg, f" Анализирую связи: <b>{html.escape(title)}</b>...", parse_mode="HTML")
                
                clean_title = clean_yt_title(title)
                real_genre = await get_track_genre(http_session, clean_title) or next_genre
                new_artist = extract_artist(clean_title)
                
                # Пишем в Журнал админки
                try:
                    from src.web_admin import add_log
                    add_log(f" Поток: вшит {new_artist} | Жанр: {real_genre.upper()}")
                except: pass

                await db_add_to_lite_library(user_id, title, url)
                await add_user_preference(user_id, title, genre=real_genre)
                
                #  ИСПРАВЛЕНИЕ: Теперь бот записывает и жанры, и артистов!
                await record_user_transition(user_id, "start", current_genre, real_genre)
                if last_artist and new_artist: 
                    await record_artist_transition(user_id, last_artist, new_artist)
                
                ACTIVE_TASKS.discard(user_id) # Освобождаем пользователя
                await upload_and_delete(message.chat.id, path, title, wait_msg, get_main_menu(), artist=new_artist, genre=real_genre, url=url)
                return
        
        await safe_delete(wait_msg)
        await send_next_stream_track(message, user_id, attempt + 1)
        
    except Exception as e:
        print(f"Ошибка потока: {e}")
        ACTIVE_TASKS.discard(user_id)
        await bot.send_message(message.chat.id, "❌ Произошел сбой потока.", reply_markup=get_player_menu())

# ==========================================
#  ПЛЕЕР: БИБЛИОТЕКА И ДИСКАВЕРИ
# ==========================================
async def render_text_library_page(user_id, page=0):
    lib = await db_get_lite_library(user_id)
    if not lib: return "Твоя облачная библиотека пуста.", None
    songs = list(lib.items())
    ITEMS_PER_PAGE = 10
    total_pages = max(1, (len(songs) - 1) // ITEMS_PER_PAGE + 1)
    start, end = page * ITEMS_PER_PAGE, page * ITEMS_PER_PAGE + ITEMS_PER_PAGE
    text = f"☁️ <b>Облачная коллекция (Стр. {page+1}/{total_pages}):</b>\n<i>Файлы не занимают места. При клике я скачаю трек заново.</i>"
    kb = [[InlineKeyboardButton(text=f"☁️ {t[:35]}...", callback_data=f"getcloud_{start+i}")] for i, (t, u) in enumerate(songs[start:end])]
    
    nav_row = []
    if page > 0: nav_row.append(InlineKeyboardButton(text="⬅️", callback_data=f"libpage_{page-1}"))
    nav_row.append(InlineKeyboardButton(text=f"📄 {page+1}/{total_pages}", callback_data="ignore"))
    if page < total_pages - 1: nav_row.append(InlineKeyboardButton(text="➡️", callback_data=f"libpage_{page+1}"))
    if len(nav_row) > 1: kb.append(nav_row)
    kb.append([InlineKeyboardButton(text="🔙 Назад", callback_data="nav_player")])
    return text, InlineKeyboardMarkup(inline_keyboard=kb)

@dp.callback_query(F.data.startswith("libpage_"))
async def process_library_page(callback: CallbackQuery):
    await safe_answer(callback)
    text, kb = await render_text_library_page(callback.from_user.id, int(callback.data.split("_")[1]))
    await safe_edit(callback.message, text, kb)

@dp.callback_query(F.data.startswith("getcloud_"))
async def process_get_cloud_song(callback: CallbackQuery):
    user_id = callback.from_user.id
    if user_id in ACTIVE_TASKS: return await safe_answer(callback, " Идет загрузка!", show_alert=True)
    ACTIVE_TASKS.add(user_id)
    await safe_answer(callback, " Распаковываю...") 
    
    lib = await db_get_lite_library(user_id)
    songs = list(lib.items())
    idx = int(callback.data.split("_")[1])
    if idx >= len(songs):
        ACTIVE_TASKS.discard(user_id)
        return await safe_answer(callback, "❌ Ошибка.", show_alert=True)
        
    title, url = songs[idx]
    wait_msg = await bot.send_message(callback.message.chat.id, f"☁️ Восстанавливаю: <b>{html.escape(title)}</b>...", parse_mode="HTML")
    try:
        success, result_path = await safe_download(url, get_user_dir(user_id))
        if success:
            artist, genre = extract_artist(title), await get_track_genre(http_session, title) or "pop"
            await upload_and_delete(callback.message.chat.id, result_path, title, wait_msg, artist=artist, genre=genre, url=url)
        else: await safe_edit(wait_msg, "❌ Не удалось восстановить.")
    finally: ACTIVE_TASKS.discard(user_id)

@dp.callback_query(F.data == "discovery_menu")
async def discovery_menu(callback: CallbackQuery):
    await safe_answer(callback)
    await safe_delete(callback.message)
    kb = [[InlineKeyboardButton(text="🎲 Довериться ИИ", callback_data="disc_gen_auto")], [InlineKeyboardButton(text="🔙 Назад", callback_data="nav_player")]]
    await bot.send_message(callback.message.chat.id, " <b>Режим Дискавери</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")

@dp.callback_query(F.data.startswith("disc_gen_"))
async def start_discovery(callback: CallbackQuery):
    user_id = callback.from_user.id
    await safe_answer(callback, " Запускаю алгоритм...")
    discovery_sessions[user_id] = {}
    await safe_delete(callback.message)
    await send_next_discovery_track(callback.message, user_id)

async def send_next_discovery_track(message: Message, user_id: int, attempt: int = 1):
    if attempt > 3: return await bot.send_message(message.chat.id, "❌ Слишком много битых ссылок.", reply_markup=get_main_menu())
    wait_msg = await bot.send_message(message.chat.id, f"🎧 Ищу трек... (Попытка {attempt}/3)")
    
    session_data = discovery_sessions.get(user_id, {})
    prev_genre = session_data.get('last_genre', 'start')
    current_genre = session_data.get('genre') or "pop"
    recent_genres, recent_artists = await get_recent_history(user_id, 3)
    last_artist = recent_artists[-1] if recent_artists else None
    
    next_genre = await get_next_user_genre(user_id, prev_genre, current_genre, recent_genres)
    query_target = await get_track_by_genre(http_session, next_genre)
    if not query_target: query_target = f"{next_genre.replace('_', ' ')} trending"
    
    results = await asyncio.to_thread(search_tracks_on_youtube, query_target, 1)
    if not results:
        await safe_delete(wait_msg)
        return await send_next_discovery_track(message, user_id, attempt + 1) 
         
    url, title = results[0]['url'], results[0]['title']
    wait_msg = await safe_edit(wait_msg, f"⬇️ Качаю: {html.escape(title)}...")
    success, result_path = await safe_download(url, get_user_dir(user_id))
    
    if not success:
         await safe_delete(wait_msg)
         return await send_next_discovery_track(message, user_id, attempt + 1)
         
    discovery_sessions[user_id] = {'filepath': result_path, 'genre': next_genre, 'query': query_target, 'last_genre': current_genre, 'prev_genre': prev_genre, 'title': title, 'url': url, 'last_artist': last_artist, 'new_artist': extract_artist(title)}
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👍 Забрать", callback_data="tinder_like"), InlineKeyboardButton(text="👎 Скип", callback_data="tinder_dislike")],
        [InlineKeyboardButton(text="🛑 Выйти в меню", callback_data="tinder_stop")]
    ])
    await upload_and_delete(message.chat.id, result_path, title, wait_msg, extra_keyboard=kb, url=url)

@dp.callback_query(F.data == "tinder_like")
async def tinder_like(callback: CallbackQuery):
    await safe_answer(callback, " Забрали!") 
    user_id = callback.from_user.id
    session = discovery_sessions.get(user_id)
    if not session: return
    await db_add_to_lite_library(user_id, session['title'], session['url'])
    await record_user_transition(user_id, session.get('prev_genre', 'start'), session['last_genre'], session['genre'])
    if session.get('last_artist'): await record_artist_transition(user_id, session['last_artist'], session['new_artist'])
    await add_user_preference(user_id, session['query'], genre=session['genre'])
    await safe_delete(callback.message)
    await send_next_discovery_track(callback.message, user_id)

@dp.callback_query(F.data == "tinder_dislike")
async def tinder_dislike(callback: CallbackQuery):
    await safe_answer(callback, "🗑 Скип!") 
    await safe_delete(callback.message)
    await send_next_discovery_track(callback.message, callback.from_user.id)

@dp.callback_query(F.data == "tinder_stop")
async def tinder_stop(callback: CallbackQuery):
    await safe_answer(callback) 
    await safe_delete(callback.message)
    await bot.send_message(callback.message.chat.id, "🎧 Вышли из Тиндера.", reply_markup=get_main_menu())

# ==========================================
#  ПРОФИЛЬ: АУРА И НЕЙРО-ГРАФ
# ==========================================
@dp.callback_query(F.data == "show_aura")
async def process_show_aura(callback: CallbackQuery):
    await safe_answer(callback)
    wait_msg = await callback.message.answer("✨ <b>Считываю ауру...</b>", parse_mode="HTML")
    
    user_id = callback.from_user.id
    db = await load_user_markov(user_id, is_artist=False)
    weights = {}
    for source, transitions in db.items():
        if source == "_BANNED_": continue
        for tgt, weight in transitions.items():
            if tgt not in ["start", "ROOT"]: weights[tgt] = weights.get(tgt, 0) + weight
                
    if not weights: 
        await safe_delete(wait_msg)
        return await bot.send_message(callback.message.chat.id, "❌ У тебя пока мало треков!", reply_markup=get_profile_menu())
        
    top_genres = [item[0] for item in sorted(weights.items(), key=lambda x: x[1], reverse=True)[:3]]
    
    try:
        buf = await asyncio.to_thread(generate_aura_image, top_genres)
        #  Используем getvalue() — он работает железобетонно
        photo = BufferedInputFile(buf.getvalue(), filename="aura.jpg")
        
        await safe_delete(wait_msg)
        await bot.send_photo(
            chat_id=callback.message.chat.id, photo=photo,
            caption="🌌 <b>Твоя Музыкальная Аура</b>", parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Назад", callback_data="nav_profile")]])
        )
    except Exception as e:
        await safe_edit(wait_msg, f"❌ Ошибка генерации: {e}")
        
async def get_text_dna(user_id, is_artist=False):
    data = await db_load_markov(user_id, is_artist)
    if not data: return None
    weights = {}
    for source, transitions in data.items():
        if source == "_BANNED_": continue
        src = source.split("|")[-1] if "|" in source else source
        if src not in ["start", "ROOT"]: weights[src] = weights.get(src, 0) + sum(transitions.values())
        for tgt, weight in transitions.items():
            if tgt not in ["start", "ROOT"]: weights[tgt] = weights.get(tgt, 0) + weight

    if not weights: return None
    total = sum(weights.values())
    if total == 0: return None

    sorted_items = sorted(weights.items(), key=lambda x: x[1], reverse=True)[:10]
    title = "🎤 ТВОЙ ТОП ИСПОЛНИТЕЛЕЙ" if is_artist else "🕸 ТВОЯ МУЗЫКАЛЬНАЯ ДНК"
    text = f"<b>{title}</b>\n\n"
    for item, w in sorted_items:
        perc = int((w / total) * 100)
        text += f"▪️ <b>{item if is_artist else item.replace('_', ' ').title()}</b>\n   <code>{'▓'*(perc//10)}{'░'*(10-(perc//10))} {perc:02d}%</code>\n\n"
    return text, sorted_items

@dp.callback_query(F.data == "visualize_markov")
async def process_visualize_markov(callback: CallbackQuery): await render_dna_view(callback, "genres")

@dp.callback_query(F.data.startswith("dna_view_"))
async def switch_dna_view(callback: CallbackQuery): await render_dna_view(callback, callback.data.split("_")[2])

async def render_dna_view(callback: CallbackQuery, view_type: str):
    await safe_answer(callback)
    user_id, is_art = callback.from_user.id, (view_type == "artists")
    result = await get_text_dna(user_id, is_art)
    btn = InlineKeyboardButton(text=" Жанры" if is_art else "🎤 Исполнители", callback_data="dna_view_genres" if is_art else "dna_view_artists")

    if not result:
        kb = InlineKeyboardMarkup(inline_keyboard=[[btn], [InlineKeyboardButton(text="🎵 Добавить трек", callback_data="dna_add_track")], [InlineKeyboardButton(text="🔙 Назад", callback_data="nav_profile")]])
        return await safe_edit(callback.message, f"❌ <b>Пусто.</b> Добавь треки!", kb)

    dna_text, sorted_items = result
    kb_list = [[btn], [InlineKeyboardButton(text="🎵 Добавить трек", callback_data="dna_add_track")]]
    
    for item, _ in sorted_items: 
        display_name = (item if is_art else item.replace('_', ' ').title())[:20]
        safe_item = item[:30] 
        kb_list.append([
            InlineKeyboardButton(text=f"📉 {display_name}", callback_data=f"{'nerfart' if is_art else 'nerfgen'}_{safe_item}"),
            InlineKeyboardButton(text="🚫 Бан", callback_data=f"{'banart' if is_art else 'bangen'}_{safe_item}")
        ])
        
    kb_list.append([InlineKeyboardButton(text="🔙 Назад", callback_data="nav_profile")])
    await safe_edit(callback.message, dna_text, InlineKeyboardMarkup(inline_keyboard=kb_list))

@dp.callback_query(F.data.startswith("nerfgen_"))
async def perform_nerf_genre(callback: CallbackQuery):
    g_safe = callback.data[len("nerfgen_"):] 
    db = await load_user_markov(callback.from_user.id, False)
    for g in [k for k in db.keys() if k.startswith(g_safe)]:
        for src in list(db.keys()):
            if g in db[src]: db[src][g] = max(1, db[src][g] // 2)
        if g in db:
            for tgt in db[g]: db[g][tgt] = max(1, db[g][tgt] // 2)
    await save_user_markov(callback.from_user.id, db, False)
    await safe_answer(callback, "📉 Жанр ослаблен!", True)
    await render_dna_view(callback, "genres")

@dp.callback_query(F.data.startswith("nerfart_"))
async def perform_nerf_artist(callback: CallbackQuery):
    a_safe = callback.data[len("nerfart_"):] 
    db = await load_user_markov(callback.from_user.id, True)
    for a in [k for k in db.keys() if k.startswith(a_safe)]:
        for src in list(db.keys()):
            if a in db[src]: db[src][a] = max(1, db[src][a] // 2)
        if a in db:
            for tgt in db[a]: db[a][tgt] = max(1, db[a][tgt] // 2)
    await save_user_markov(callback.from_user.id, db, True)
    await safe_answer(callback, "📉 Артист ослаблен!", True)
    await render_dna_view(callback, "artists")

@dp.callback_query(F.data.startswith("bangen_"))
async def perform_ban_genre(callback: CallbackQuery):
    g_safe = callback.data[len("bangen_"):]
    db = await load_user_markov(callback.from_user.id, False)
    if "_BANNED_" not in db: db["_BANNED_"] = {}
    for g in [k for k in db.keys() if k.startswith(g_safe) and k != "_BANNED_"]:
        db["_BANNED_"][g] = 1 
        if g in db: del db[g]
        for src in list(db.keys()):
            if src != "_BANNED_" and g in db[src]: del db[src][g]
    await save_user_markov(callback.from_user.id, db, False)
    await safe_answer(callback, f"🚫 Жанр отправлен в ЧЕРНЫЙ СПИСОК!", True)
    await render_dna_view(callback, "genres")

@dp.callback_query(F.data.startswith("banart_"))
async def perform_ban_artist(callback: CallbackQuery):
    a_safe = callback.data[len("banart_"):] 
    db = await load_user_markov(callback.from_user.id, True)
    if "_BANNED_" not in db: db["_BANNED_"] = {}
    for a in [k for k in db.keys() if k.startswith(a_safe) and k != "_BANNED_"]:
        db["_BANNED_"][a] = 1 
        if a in db: del db[a]
        for src in list(db.keys()):
            if src != "_BANNED_" and a in db[src]: del db[src][a]
    await save_user_markov(callback.from_user.id, db, True)
    await safe_answer(callback, f"🚫 Артист отправлен в ЧЕРНЫЙ СПИСОК!", True)
    await render_dna_view(callback, "artists")

@dp.callback_query(F.data == "dna_add_track")
async def dna_add_track_start(callback: CallbackQuery, state: FSMContext):
    await safe_answer(callback)
    await safe_edit(callback.message, "🎵 <b>Скинь мне трек или ссылку:</b>", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Назад", callback_data="nav_profile")]]))
    await state.set_state(DNAEdit.waiting_for_track)

@dp.message(DNAEdit.waiting_for_track)
async def process_dna_add_track(message: Message, state: FSMContext):
    query = message.text.strip()
    user_id = message.from_user.id
    wait_msg = await message.answer(" Анализирую...")
    results = await asyncio.to_thread(search_tracks_on_youtube, query, 1)
    if not results: return await safe_edit(wait_msg, "❌ Не найдено.")
    
    title, url = results[0]['title'], results[0]['url']
    clean_title = title.replace("(Official Video)", "").replace("(Official Audio)", "").strip()
    genre = await get_track_genre(http_session, clean_title) or "pop"
    artist = extract_artist(clean_title)
    
    recent_genres, recent_artists = await get_recent_history(user_id, 2)
    await record_user_transition(user_id, "start", recent_genres[-1] if recent_genres else "start", genre)
    await record_artist_transition(user_id, recent_artists[-1] if recent_artists else "ROOT", artist)
    await add_user_preference(user_id, title, genre)
    await db_add_to_lite_library(user_id, title, url)
    
    await safe_delete(wait_msg)
    await message.answer(f" Успешно! Жанр <b>{genre.upper()}</b> и артист <b>{artist}</b> влиты.", parse_mode="HTML", reply_markup=get_main_menu())
    await state.clear()

# ==========================================
#  INLINE РЕЖИМ
# ==========================================
@dp.inline_query()
async def inline_search(inline_query: InlineQuery):
    query = inline_query.query.strip()
    if not query or len(query) < 2: return 
        
    results = await asyncio.to_thread(search_tracks_on_youtube, query, 5)
    articles = []
    for i, res in enumerate(results):
        title, url, duration = res.get('title', 'Unknown'), res.get('url', ''), res.get('duration', 0)
        mins, secs = divmod(int(duration), 60)
        articles.append(InlineQueryResultArticle(
            id=str(i), title=title, description=f" Длительность: {mins}:{secs:02d} | Нажми, чтобы отправить",
            input_message_content=InputTextMessageContent(message_text=f"🎧 <b>{html.escape(title)}</b>\n{url}", parse_mode="HTML")
        ))
        
    try: await inline_query.answer(articles, cache_time=10, is_personal=True)
    except: pass 

# ==========================================
#  ЗАПУСК
# ==========================================
async def main():
    global http_session
    print("🗄 Подключаю базу данных SQLite...")
    await init_db()
    
    loop = asyncio.get_running_loop()
    loop.set_default_executor(concurrent.futures.ThreadPoolExecutor(max_workers=100))
    http_session = aiohttp.ClientSession()
    
    print(" MusicBot LITE запущен! Режим МНОГОПОТОЧНОСТИ активирован.")
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        
        #  БЕЗОПАСНЫЙ ЗАПУСК FLASK-АДМИНКИ (В отдельном потоке)
        try:
            from src.web_admin import start_web_admin
            # Передаем и бота, и цикл событий (loop). Обрати внимание: без await!
            start_web_admin(bot, loop)  
        except Exception as e:
            print(f"⚠️ ВНИМАНИЕ: Flask-админка не запустилась! Причина: {e}")
            
        await dp.start_polling(bot)
    finally:
        await http_session.close()

if __name__ == "__main__":
    asyncio.run(main())