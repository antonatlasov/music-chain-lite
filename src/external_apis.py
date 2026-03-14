import os
import aiohttp
import urllib.parse
import re
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

#  Берем ключ из .env, если его там нет — используем стандартный бесплатный тест-ключ "1"
TADB_API_KEY = os.getenv("TADB_API_KEY", "1")

# ==========================================
# 📜 GENIUS API (Тексты и рекомендации)
# ==========================================
async def fetch_genius_data(http_session, query):
    """Ищет песню на Genius и парсит идеальный текст"""
    search_url = f"https://genius.com/api/search/multi?q={urllib.parse.quote(query)}"
    try:
        async with http_session.get(search_url, timeout=5) as resp:
            data = await resp.json()
            sections = data.get("response", {}).get("sections", [])
            song_url = None
            
            for sec in sections:
                if sec.get("type") == "song":
                    hits = sec.get("hits", [])
                    if hits:
                        song_url = hits[0]["result"]["url"]
                        break
            
            if not song_url:
                return None

        async with http_session.get(song_url, timeout=5) as resp:
            html = await resp.text()
            soup = BeautifulSoup(html, "html.parser")
            
            lyrics_divs = soup.find_all("div", class_=re.compile("^Lyrics__Container"))
            if not lyrics_divs:
                return None
            
            lyrics = "\n".join([div.get_text(separator="\n").strip() for div in lyrics_divs])
            lyrics = re.sub(r'\n{3,}', '\n\n', lyrics)
            return lyrics

    except Exception as e:
        print(f"❌ Ошибка Genius: {e}")
        return None

# ==========================================
#  THE AUDIO DB (Биографии и промо)
# ==========================================
async def fetch_tadb_bio(http_session, artist):
    """Получает биографию артиста из TADB"""
    #  Используем переменную TADB_API_KEY вместо жесткой цифры
    url = f"https://www.theaudiodb.com/api/v1/json/{TADB_API_KEY}/search.php?s={urllib.parse.quote(artist)}"
    try:
        async with http_session.get(url, timeout=5) as resp:
            if resp.status == 200:
                data = await resp.json()
                artists = data.get('artists')
                
                if artists and isinstance(artists, list):
                    art = artists[0]
                    bio = art.get('strBiographyRU') or art.get('strBiographyEN')
                    thumb = art.get('strArtistThumb')
                    
                    if bio:
                        return bio, thumb
    except Exception as e:
        print(f"❌ Ошибка TADB: {e}")
        
    return None, None