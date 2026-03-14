import os
import io
from PIL import Image, ImageDraw, ImageFont, ImageFilter

AURA_THEMES = {

    # EXISTING (чуть выровнял баланс оттенков)
    "witch_house": {
        "base": "#0B0018",
        "spot1": "#6A00FF",
        "spot2": "#B026FF",
        "spot3": "#1E003D",
        "title": "НЕОНОВАЯ БЕЗДНА"
    },

    "phonk": {
        "base": "#140000",
        "spot1": "#B11226",
        "spot2": "#5A0000",
        "spot3": "#FF3C3C",
        "title": "ТЕМНЫЙ ДРИФТ"
    },

    "pop": {
        "base": "#1C0038",
        "spot1": "#FF2DA6",
        "spot2": "#FFA500",
        "spot3": "#5C007A",
        "title": "ДИСКО-ПУЛЬС"
    },

    "rock": {
        "base": "#0A0A14",
        "spot1": "#B22222",
        "spot2": "#2B0000",
        "spot3": "#6A0DAD",
        "title": "СТАЛЬНОЙ ШТОРМ"
    },

    "synthwave": {
        "base": "#09002B",
        "spot1": "#FF00F5",
        "spot2": "#00F0FF",
        "spot3": "#330066",
        "title": "РЕТРО-ХАКЕР"
    },

    "lo-fi": {
        "base": "#1B1428",
        "spot1": "#8EC5FC",
        "spot2": "#E0AFFF",
        "spot3": "#46325A",
        "title": "ЧИЛЛ-ОАЗИС"
    },

    "hip-hop": {
        "base": "#111111",
        "spot1": "#FF5E00",
        "spot2": "#FFD700",
        "spot3": "#3A2A00",
        "title": "УЛИЧНЫЙ ВАЙБ"
    },

    "ambient": {
        "base": "#02021A",
        "spot1": "#1CA7A6",
        "spot2": "#3F51B5",
        "spot3": "#10104A",
        "title": "КОСМИЧЕСКИЙ СОН"
    },

    "dance": {
        "base": "#001414",
        "spot1": "#00FFCC",
        "spot2": "#00FF66",
        "spot3": "#003333",
        "title": "КИБЕР-ТРАНС"
    },

    # NEW GENRES

    "jazz": {
        "base": "#120A08",
        "spot1": "#C19A6B",
        "spot2": "#8B4513",
        "spot3": "#3B1F0B",
        "title": "НОЧНОЙ САКС"
    },

    "metal": {
        "base": "#050505",
        "spot1": "#8B0000",
        "spot2": "#444444",
        "spot3": "#1A1A1A",
        "title": "ЖЕЛЕЗНЫЙ РИТУАЛ"
    },

    "indie": {
        "base": "#1A1F2B",
        "spot1": "#FF7F50",
        "spot2": "#7FFFD4",
        "spot3": "#2E3B55",
        "title": "НЕЗАВИСИМЫЙ СВЕТ"
    },

    "k-pop": {
        "base": "#240046",
        "spot1": "#FF00AA",
        "spot2": "#00F5D4",
        "spot3": "#3C096C",
        "title": "АЙДОЛ-ИМПУЛЬС"
    },

    "drum_and_bass": {
        "base": "#001A1A",
        "spot1": "#00FFFF",
        "spot2": "#00FF99",
        "spot3": "#003333",
        "title": "НЕОНОВЫЙ РАЗГОН"
    },

    "house": {
        "base": "#0A0014",
        "spot1": "#FF0099",
        "spot2": "#00FFCC",
        "spot3": "#220033",
        "title": "КЛУБНЫЙ ГИПНОЗ"
    },

    "techno": {
        "base": "#050505",
        "spot1": "#00FF00",
        "spot2": "#009900",
        "spot3": "#1A1A1A",
        "title": "ИНДУСТРИАЛЬНЫЙ ПУЛЬС"
    },

    "afrobeats": {
        "base": "#1A1200",
        "spot1": "#FFB703",
        "spot2": "#FB8500",
        "spot3": "#3A2A00",
        "title": "СОЛНЕЧНЫЙ ГРУВ"
    },

    "reggaeton": {
        "base": "#140A00",
        "spot1": "#FF5400",
        "spot2": "#FFD60A",
        "spot3": "#3A1F00",
        "title": "ЛАТИНСКИЙ ОГОНЬ"
    },

    "rnb": {
        "base": "#14001F",
        "spot1": "#C77DFF",
        "spot2": "#F72585",
        "spot3": "#240046",
        "title": "НЕОНОВЫЙ СОУЛ"
    },

    "classical": {
        "base": "#0F0F1A",
        "spot1": "#D4AF37",
        "spot2": "#8C7853",
        "spot3": "#1C1C2B",
        "title": "ЗОЛОТОЙ ЗАЛ"
    }
}
DEFAULT_THEME = {"base": "#050012", "spot1": "#4B0082", "spot2": "#8A2BE2", "spot3": "#00BFFF", "title": "ИСКАТЕЛЬ РИТМОВ"}

def get_font(size):
    """Ищет жирный шрифт в папке src"""
    current_dir = os.path.dirname(__file__)
    for file in os.listdir(current_dir):
        if file.lower().endswith(".ttf"):
            return ImageFont.truetype(os.path.join(current_dir, file), size)
    return ImageFont.load_default()

def get_fitted_font(text, max_width, start_size):
    """ УМНЫЙ АВТО-САЙЗИНГ: Уменьшает шрифт, если текст слишком длинный"""
    size = start_size
    font = get_font(size)
    # Пока ширина текста больше доступного места на экране, уменьшаем размер
    while font.getlength(text) > max_width and size > 20:
        size -= 4
        font = get_font(size)
    return font

def generate_aura_image(top_genres):
    main_genre = top_genres[0] if top_genres else "unknown"
    
    theme = DEFAULT_THEME
    for key, val in AURA_THEMES.items():
        if key in main_genre.lower():
            theme = val
            break
            
    # ==========================================
    # 🎨 1. ЧИСТЫЙ ГРАДИЕНТ
    # ==========================================
    small_w, small_h = 270, 480
    bg = Image.new("RGB", (small_w, small_h), theme["base"])
    draw_bg = ImageDraw.Draw(bg)
    
    draw_bg.ellipse((-150, -150, 300, 300), fill=theme["spot1"])
    draw_bg.ellipse((50, 200, 500, 650), fill=theme["spot2"])
    if "spot3" in theme:
        draw_bg.ellipse((-100, 350, 200, 650), fill=theme["spot3"])
    
    bg = bg.filter(ImageFilter.GaussianBlur(radius=90))
    img = bg.resize((1080, 1920), resample=Image.Resampling.BICUBIC).convert("RGBA")
    
    # ==========================================
    # 💥 2. ЖУРНАЛЬНАЯ ФОНОВАЯ ТИПОГРАФИКА (WATERMARK)
    # ==========================================
    # Создаем прозрачный слой для огромного текста
    watermark = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    wm_draw = ImageDraw.Draw(watermark)
    wm_font = get_font(250) # Гигантский шрифт
    
    # Рисуем главный жанр с очень низкой прозрачностью
    wm_text = main_genre.replace('_', ' ').upper()
    wm_draw.text((0, 0), wm_text, font=wm_font, fill=(255, 255, 255, 12)) 
    
    # Поворачиваем на 90 градусов (вертикально) и клеим на правый край фона
    watermark = watermark.rotate(90, expand=True)
    img.paste(watermark, (650, 150), watermark)

    draw = ImageDraw.Draw(img)

    # ==========================================
    # 📝 3. ПРЕМИУМ-ТИПОГРАФИКА И ВЕРСТКА
    # ==========================================
    try:
        font_logo = get_font(28)
        font_title = get_font(160)
        font_vibe = get_font(50)
        font_number = get_font(90)
    except:
        font_logo = font_title = ImageFont.load_default()

    margin_left = 120
    max_text_width = 1080 - margin_left - 180 - 50 # Максимальная ширина для жанра

    draw.text((margin_left, 120), "Revro Music Algorithm", font=font_logo, fill=(255, 255, 255, 150))
    draw.text((margin_left, 350), "ТВОЯ\nАУРА", font=font_title, fill=(255, 255, 255, 255))
    draw.text((margin_left, 700), theme["title"], font=font_vibe, fill=(255, 255, 255, 180))

    # СПИСОК ЖАНРОВ С АВТО-САЙЗИНГОМ
    y_offset = 1050
    for i, genre in enumerate(top_genres[:3]):
        display_genre = genre.replace('_', ' ').upper()
        
        # Цифры 01, 02, 03
        draw.text((margin_left, y_offset), f"0{i+1}", font=font_number, fill=(255, 255, 255, 80))
        
        #  Вычисляем идеальный размер шрифта для этого конкретного жанра!
        base_size = 110 if i == 0 else 90
        fitted_font = get_fitted_font(display_genre, max_text_width, base_size)
        
        # Рисуем жанр
        alpha = 255 if i == 0 else 150
        draw.text((margin_left + 180, y_offset - 10), display_genre, font=fitted_font, fill=(255, 255, 255, alpha))
            
        y_offset += 180

    draw.text((margin_left, 1750), "2 0 2 6", font=font_logo, fill=(255, 255, 255, 100))

    # ==========================================
    # 📦 4. ЭКСПОРТ
    # ==========================================
    final_img = img.convert("RGB")
    buf = io.BytesIO()
    final_img.save(buf, format='JPEG', quality=95)
    buf.seek(0)
    
    return buf