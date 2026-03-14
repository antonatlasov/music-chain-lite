import yt_dlp
import os

def search_tracks_on_youtube(query, limit=5):
    """СВЕРХБЫСТРЫЙ поиск треков (Бронебойный от зависаний)"""
    print(f"🔎 yt-dlp ищет: {query}...")
    
    fetch_limit = limit * 2 
    
    ydl_opts = {
        'extract_flat': True, 
        'noplaylist': True,
        'quiet': True,
        'no_warnings': True,
        'ignoreerrors': True,
        
        #  БРОНЕЖИЛЕТ ОТ ЗАВИСАНИЙ:
        'socket_timeout': 5,         # Отрубаем, если Ютуб думает дольше 5 секунд
        'retries': 0,                # Никаких повторных попыток (упало - значит упало)
        'source_address': '0.0.0.0', # Принудительный IPv4 (Ютуб часто бесконечно висит на IPv6)
    }
    
    results = []
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{fetch_limit}:{query}", download=False)
            if info and 'entries' in info:
                for entry in info['entries']:
                    if not entry:
                        continue
                        
                    duration = entry.get('duration')
                    if duration is None:
                        duration = 0
                        
                    if duration > 0 and (duration < 60 or duration > 600):
                        continue
                        
                    results.append({
                        'title': entry.get('title', 'Unknown'),
                        'url': entry.get('url') or entry.get('webpage_url'),
                        'duration': duration
                    })
                    
                    if len(results) >= limit:
                        break
                        
    except Exception as e:
        print(f"❌ Ошибка поиска: {e}")
        
    return results

def download_track_by_url(url, save_path=None):
    print(f"⬇️ yt-dlp качает: {url}...")
    temp_dir = "temp"
    os.makedirs(temp_dir, exist_ok=True)
    
    ydl_opts = {
        'format': 'bestaudio/best',
        'outtmpl': os.path.join(save_path, '%(title)s.%(ext)s'),
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }],
        'quiet': True,
        'no_warnings': True,
        
        #  БРОНЕЖИЛЕТ ДЛЯ СКАЧИВАНИЯ:
        'retries': 10,                 # Пробуем переподключиться 10 раз, если связь оборвалась
        'fragment_retries': 10,        # Пробуем докачать кусок 10 раз
        'http_chunk_size': 10485760,   # Качаем кусками по 10 МБ (обходит обрывы Ютуба)
        
        # Оставляем обход блокировок (если он у тебя был)
        'extractor_args': {'youtube': {'player_client': ['web', 'android']}}, 
        'js_runtimes': {'node': {}},
        'remote_components': ['ejs:github']
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info: return False, None
            
            base_filename = ydl.prepare_filename(info)
            mp3_path = os.path.splitext(base_filename)[0] + '.mp3'
            
            if os.path.exists(mp3_path): return True, mp3_path
            if os.path.exists(base_filename): return True, base_filename
                
            return False, None
    except Exception as e:
        print(f"Ошибка скачивания: {e}")
        return False, None