import random
import datetime
from src.database import db_load_markov, db_save_markov, db_get_profile

# ==========================================
# 🛑 ПРАВИЛА И НОРМАЛИЗАЦИЯ
# ==========================================

BANNED_GENRES = {
    "classical_music", "opera", "symphony", "orchestra", 
    "podcast", "audiobook", "sleep_sounds", "white_noise", 
    "nature_sounds", "asmr", "comedy", "spoken_word"
}

GENRE_SYNONYMS = {
    "hip hop": "hip-hop",
    "hip_hop": "hip-hop",
    "rap": "hip-hop",
    "rnb": "r&b",
    "r_n_b": "r&b",
    "rock_n_roll": "rock",
    "electronic": "electronica",
    "edm": "dance_pop",
    "ost": "soundtrack"
}

def normalize_genre(genre):
    """Каноническая форма жанра"""
    if not genre:
        return "pop"
    clean_genre = genre.lower().strip().replace(" ", "_")
    return GENRE_SYNONYMS.get(clean_genre, clean_genre)

# ==========================================
# 🕒 БИОРИТМЫ (Фолбэк для Exploration)
# ==========================================

DEFAULT_MORNING = ["rock", "pop", "dance_pop", "drum_and_bass", "house", "trap", "synthwave", "hip-hop"]
DEFAULT_NIGHT = ["lo-fi", "chillout", "jazz", "dreampop", "shoegaze", "post_rock", "downtempo", "r&b"]
WORK_FOCUS = ["lo-fi", "synthwave", "ambient_techno", "post_rock", "jazz", "neo_classical", "deep_house"]
COMMUTE_HOME = ["indie_rock", "pop_rock", "synth_pop", "r&b", "hip-hop", "classic_rock"]
WEEKEND_DAY = ["pop", "indie_pop", "house", "synthwave", "hip-hop", "funk", "disco"]
FRIDAY_NIGHT = ["dance", "dance_pop", "house", "club", "tech_house", "party"]
MONDAY_MORNING = ["phonk", "hard_rock", "metalcore", "workout", "trap", "drum_and_bass"]
SUNDAY_CHILL = ["lo-fi", "acoustic", "chillout", "ambient_pop", "neo_soul", "indie"]

async def get_biorhythm_genre(user_id):
    profile = await db_get_profile(user_id)
    tz_offset = profile.get("timezone_offset", 3) 
    user_base_genre = normalize_genre(profile.get("genre", "pop"))
    use_bio = profile.get("use_bio", True) 
    
    db = await load_user_markov(user_id, is_artist=False)
    user_banned = set(db.get("_BANNED_", {}).keys())
    
    if not use_bio:
        all_known_genres = [g for g in db.keys() if g not in ("_BANNED_", "start", "ROOT") and "|" not in g]
        valid_genres = [g for g in all_known_genres if g not in user_banned]
        if valid_genres:
            return random.choice(valid_genres)
        return user_base_genre
        
    now = datetime.datetime.utcnow() + datetime.timedelta(hours=tz_offset)
    user_hour = now.hour
    weekday = now.weekday() 
    
    if weekday in [4, 5] and 19 <= user_hour <= 23: pool = FRIDAY_NIGHT
    elif weekday == 0 and 6 <= user_hour <= 11: pool = MONDAY_MORNING
    elif weekday == 6 and 17 <= user_hour <= 23: pool = SUNDAY_CHILL
    elif 6 <= user_hour <= 10: pool = DEFAULT_MORNING
    elif 11 <= user_hour <= 17 and weekday < 5: pool = WORK_FOCUS 
    elif 18 <= user_hour <= 20 and weekday < 5: pool = COMMUTE_HOME 
    elif 11 <= user_hour <= 18 and weekday >= 5: pool = WEEKEND_DAY 
    else: pool = DEFAULT_NIGHT

    pool = [g for g in pool if g not in user_banned]
    if not pool: pool = ["pop", "synthwave"] 
    
    if random.random() < 0.20 and user_base_genre not in user_banned:
        return user_base_genre
    return random.choice(pool)

# ==========================================
# 🧠 МАТРИЦА И LAZY DECAY (Забывание старого)
# ==========================================

def apply_lazy_decay(transitions, threshold=20, decay_factor=0.85):
    """
    Математическое затухание (Time Decay).
    Если сумма весов переходов из одного состояния превышает порог,
    мы умножаем все веса на decay_factor. 
    Связи слабее 0.5 удаляются, чтобы очистить граф от мусора.
    """
    total_weight = sum(transitions.values())
    if total_weight > threshold:
        new_transitions = {}
        for tgt, weight in transitions.items():
            new_weight = weight * decay_factor
            if new_weight >= 0.5: # Чистим слабые/старые связи
                new_transitions[tgt] = round(new_weight, 3)
        return new_transitions
    return transitions

async def load_user_markov(user_id, is_artist=False):
    return await db_load_markov(user_id, is_artist)

async def save_user_markov(user_id, data, is_artist=False):
    await db_save_markov(user_id, data, is_artist)

async def record_user_transition(user_id, prev_genre, current_genre, next_genre):
    if not current_genre or not next_genre: return
    
    prev_genre = normalize_genre(prev_genre)
    current_genre = normalize_genre(current_genre)
    next_genre = normalize_genre(next_genre)

    db = await load_user_markov(user_id, is_artist=False)
    
    # 2-й порядок (Жанр А + Жанр Б -> Жанр В)
    state2 = f"{prev_genre}|{current_genre}"
    if state2 not in db: db[state2] = {}
    db[state2][next_genre] = db[state2].get(next_genre, 0.0) + 1.0
    db[state2] = apply_lazy_decay(db[state2]) #  Применяем затухание
    
    # 1-й порядок (Жанр Б -> Жанр В)
    if current_genre not in db: db[current_genre] = {}
    db[current_genre][next_genre] = db[current_genre].get(next_genre, 0.0) + 1.0
    db[current_genre] = apply_lazy_decay(db[current_genre]) #  Применяем затухание
    
    await save_user_markov(user_id, db, is_artist=False)

async def record_artist_transition(user_id, current_artist, next_artist):
    if not current_artist or not next_artist: return
    db = await load_user_markov(user_id, is_artist=True)
    
    if current_artist not in db: db[current_artist] = {}
    db[current_artist][next_artist] = db[current_artist].get(next_artist, 0.0) + 1.0
    db[current_artist] = apply_lazy_decay(db[current_artist], threshold=15, decay_factor=0.8)
    
    await save_user_markov(user_id, db, is_artist=True)

def weighted_random_choice(transitions):
    """Выбор на основе вероятностей P(B|A)"""
    if not transitions: return None
    keys = list(transitions.keys())
    weights = list(transitions.values())
    return random.choices(keys, weights=weights, k=1)[0]

# ==========================================
#  DYNAMIC EPSILON (Выбор следующего трека)
# ==========================================

async def get_next_user_genre(user_id, prev_genre, current_genre, recent_history):
    db = await load_user_markov(user_id, is_artist=False)
    user_banned = set(db.get("_BANNED_", {}).keys()) 
    
    prev_genre = normalize_genre(prev_genre)
    current_genre = normalize_genre(current_genre)
    
    #  ДИНАМИЧЕСКИЙ EPSILON (Exploration Rate)
    # Определяем, насколько юзеру нужны "открытия" прямо сейчас
    if len(db) < 10:
        epsilon = 0.40 # Холодный старт: больше открытий
    elif len(recent_history) >= 3 and len(set(recent_history[-3:])) == 1:
        epsilon = 0.60 # Юзер застрял в цикле: агрессивно выбиваем его
    else:
        epsilon = 0.15 # Стандартный режим: 85% Exploitation, 15% Exploration
        
    next_genre = None
    
    # 🎲 Бросаем кубик (Epsilon-Greedy)
    if random.random() < epsilon:
        # EXPLORATION: Ищем новый путь
        next_genre = await get_biorhythm_genre(user_id)
    else:
        # EXPLOITATION: Используем матрицу
        state2 = f"{prev_genre}|{current_genre}"
        if state2 in db and db[state2]: 
            next_genre = weighted_random_choice(db[state2])
        elif current_genre in db and db[current_genre]: 
            next_genre = weighted_random_choice(db[current_genre])

    # Жесткая проверка на Черный Список
    if next_genre in user_banned or next_genre in BANNED_GENRES:
        next_genre = None

    # Фолбэк, если матрица пуста или выдала забаненный жанр
    if not next_genre:
        valid_history = [g for g in recent_history if g and g not in BANNED_GENRES and g not in user_banned and g != "start"]
        if valid_history and random.random() < 0.65: 
            return normalize_genre(random.choice(valid_history))
        else: 
            return await get_biorhythm_genre(user_id)
            
    return next_genre

async def get_next_artist(user_id, current_artist):
    db = await load_user_markov(user_id, is_artist=True)
    user_banned = set(db.get("_BANNED_", {}).keys()) 
    
    if current_artist in db and db[current_artist]:
        valid_transitions = {k: v for k, v in db[current_artist].items() if k not in user_banned and k != "_BANNED_"}
        if valid_transitions:
            return weighted_random_choice(valid_transitions)
    return None