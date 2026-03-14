import os
import urllib.parse
import random
import re
from dotenv import load_dotenv

load_dotenv()

#  Берем ключи от Last.fm из .env
API_KEY = os.getenv("LASTFM_API_KEY")
API_SECRET = os.getenv("LASTFM_API_SECRET")
BASE_URL = "http://ws.audioscrobbler.com/2.0/"

TRASH_TAGS = {"seen live", "favorite", "love", "awesome", "tracks", "catchy", "beautiful", "amazing", "good", "best", "masterpiece", "loved", "favorites", "favourite", "rock", "pop", "electronic", "alternative"}

#  НАШ СУПЕР-КЭШ (хранит 1000 последних жанров)
GENRE_CACHE = {}

def add_to_genre_cache(query, genre):
    if len(GENRE_CACHE) >= 1000:
        # Удаляем самый старый элемент (FIFO), чтобы не было утечки памяти
        GENRE_CACHE.pop(next(iter(GENRE_CACHE)))
    GENRE_CACHE[query.lower().strip()] = genre

async def get_track_genre(http_session, query):
    cache_key = query.lower().strip()
    if cache_key in GENRE_CACHE:
        print(f"⚡ [КЭШ] Жанр найден в памяти: {GENRE_CACHE[cache_key]}")
        return GENRE_CACHE[cache_key]

    print(f"🎵 Определение жанра для: {query}")
    artist = ""
    track_name = query
    separators = [" - ", " ~ ", " | ", " // ", " / "]
    for sep in separators:
        if sep in query:
            parts = query.split(sep, 1)
            artist = parts[0].strip()
            track_name = parts[1].strip()
            break

    try:
        if artist:
            search_url = f"{BASE_URL}?method=track.getinfo&artist={urllib.parse.quote(artist)}&track={urllib.parse.quote(track_name)}&api_key={API_KEY}&format=json"
        else:
            search_url = f"{BASE_URL}?method=track.search&track={urllib.parse.quote(query)}&api_key={API_KEY}&format=json&limit=1"
            
        async with http_session.get(search_url, timeout=5) as resp:
            data = await resp.json()
            
            if 'track' in data and isinstance(data['track'], dict):
                tags = data['track'].get('toptags', {}).get('tag', [])
            else:
                tracks = data.get('results', {}).get('trackmatches', {}).get('track', [])
                if not tracks:
                    genre = await fallback_itunes_genre(http_session, query)
                    add_to_genre_cache(query, genre)
                    return genre
                    
                found_artist = tracks[0].get('artist', '')
                found_track = tracks[0].get('name', '')
                
                tags_url = f"{BASE_URL}?method=track.gettoptags&artist={urllib.parse.quote(found_artist)}&track={urllib.parse.quote(found_track)}&api_key={API_KEY}&format=json"
                async with http_session.get(tags_url, timeout=5) as resp2:
                    data2 = await resp2.json()
                    tags = data2.get('toptags', {}).get('tag', [])

            if not tags:
                genre = await fallback_itunes_genre(http_session, query)
                add_to_genre_cache(query, genre)
                return genre

            for t in tags:
                tag_name = t.get('name', '').lower()
                if tag_name not in TRASH_TAGS and len(tag_name) > 2:
                    genre = tag_name.replace(" ", "_")
                    add_to_genre_cache(query, genre)
                    print(f" Last.fm нашел жанр: {genre}")
                    return genre

            fallback_tag = tags[0].get('name', '').lower().replace(" ", "_")
            add_to_genre_cache(query, fallback_tag)
            return fallback_tag

    except Exception as e:
        print(f"❌ Ошибка Last.fm: {e}")
        
    genre = await fallback_itunes_genre(http_session, query)
    add_to_genre_cache(query, genre)
    return genre

async def fallback_itunes_genre(http_session, query):
    try:
        clean_query = re.sub(r'\(.*?\)|\[.*?\]', '', query).strip()
        url = f"https://itunes.apple.com/search?term={urllib.parse.quote(clean_query)}&entity=song&limit=1"
        headers = {'User-Agent': 'Mozilla/5.0'}
        
        async with http_session.get(url, headers=headers, timeout=5) as resp:
            data = await resp.json(content_type=None)
            if data.get('resultCount', 0) > 0:
                return data['results'][0].get('primaryGenreName', '').lower().replace(" ", "_").replace("-", "_")
    except: pass
    return "unknown"

async def get_track_by_genre(http_session, genre, exclude_list=None):
    search_genre = genre.replace("_", " ")
    try:
        url = f"{BASE_URL}?method=tag.gettoptracks&tag={urllib.parse.quote(search_genre)}&api_key={API_KEY}&format=json&limit=50"
        async with http_session.get(url, timeout=5) as resp:
            data = await resp.json()
            tracks = data.get('tracks', {}).get('track', [])
            if tracks: return f"{random.choice(tracks)['artist']['name']} - {random.choice(tracks)['name']}"
    except: pass
    return "Rick Astley - Never Gonna Give You Up"

async def get_similar_artist(http_session, artist):
    try:
        url = f"{BASE_URL}?method=artist.getsimilar&artist={urllib.parse.quote(artist)}&api_key={API_KEY}&format=json&limit=5"
        async with http_session.get(url, timeout=5) as resp:
            data = await resp.json()
            artists = data.get('similarartists', {}).get('artist', [])
            if artists: return random.choice(artists)['name']
    except: pass
    return None