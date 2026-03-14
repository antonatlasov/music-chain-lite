import os
import json
import threading
import asyncio
import sqlite3
import datetime
import time
import html
import shutil
from flask import Flask, request, redirect, url_for, session
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()
ADMIN_LOGIN = os.getenv("ADMIN_LOGIN", "revro_admin")
ADMIN_PASS = os.getenv("ADMIN_PASS", "revro2026")

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", os.urandom(32))
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(minutes=60)

_bot = None
_loop = None
DB_PATH = "music_bot.db"
BASE_MUSIC_DIR = "user_data_lite"
START_TIME = datetime.datetime.now()

@app.after_request
def add_security_headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    return response

SYSTEM_LOGS = []

def add_log(msg):
    time_str = datetime.datetime.now().strftime("%H:%M:%S")
    SYSTEM_LOGS.insert(0, f"[{time_str}] {msg}")
    if len(SYSTEM_LOGS) > 100: SYSTEM_LOGS.pop()

def get_uptime():
    delta = datetime.datetime.now() - START_TIME
    hours, remainder = divmod(delta.seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{delta.days}д {hours}ч {minutes}м"

def get_table_info():
    if not os.path.exists(DB_PATH): return None, None
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]
        
        table_name = 'profiles' if 'profiles' in tables else ('users' if 'users' in tables else None)
        id_col = 'user_id'
        if table_name:
            cursor.execute(f"PRAGMA table_info({table_name})")
            cols = [row[1] for row in cursor.fetchall()]
            if 'user_id' in cols: id_col = 'user_id'
            elif 'id' in cols: id_col = 'id'
            elif 'chat_id' in cols: id_col = 'chat_id'
            
        conn.close()
        return table_name, id_col
    except: return None, None

def get_all_users():
    table, id_col = get_table_info()
    if not table: return []
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(f'SELECT * FROM {table}')
        users = [dict(row) for row in cursor.fetchall()]
        conn.close()
        return users, id_col
    except: return [], None

def get_user_profile(user_id):
    table, id_col = get_table_info()
    if not table: return None
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(f'SELECT * FROM {table} WHERE {id_col} = ?', (user_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None, id_col
    except: return None, None

def update_user_profile(user_id, update_data):
    table, id_col = get_table_info()
    if not table: return False
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        set_clause = ", ".join([f"{key} = ?" for key in update_data.keys()])
        values = list(update_data.values()) + [user_id] 
        cursor.execute(f'UPDATE {table} SET {set_clause} WHERE {id_col} = ?', tuple(values))
        conn.commit()
        conn.close()
        add_log(f"🛠 Профиль {user_id} обновлен администратором.")
        return True
    except: return False

def get_cache_size():
    total_size = 0
    if os.path.exists(BASE_MUSIC_DIR):
        for d, _, files in os.walk(BASE_MUSIC_DIR):
            for f in files:
                fp = os.path.join(d, f)
                if not os.path.islink(fp): total_size += os.path.getsize(fp)
    return round(total_size / (1024 * 1024), 2)

# ==========================================
# 🕸 УМНЫЙ РАДИАЛЬНЫЙ ГРАФ (ЯДРО -> ЖАНРЫ -> СУБЖАНРЫ)
# ==========================================
async def fetch_markov_async(user_id):
    try:
        from src.markov_db import load_user_markov
        return await load_user_markov(user_id, is_artist=False)
    except: return {}

def get_user_graph_data(user_id):
    if not _loop: return [], []
    future = asyncio.run_coroutine_threadsafe(fetch_markov_async(user_id), _loop)
    markov_db = future.result()
    
    nodes_dict = {}
    node_levels = {}
    edges = []
    node_counter = 1
    
    def get_node_id(name):
        nonlocal node_counter
        if name not in nodes_dict:
            nodes_dict[name] = node_counter
            node_counter += 1
        return nodes_dict[name]

    # ШАГ 1: Строим дерево связей, чтобы вычислить "глубину" жанра (Алгоритм BFS)
    adj = {}
    for src, transitions in markov_db.items():
        if src in ['_BANNED_', 'ROOT']: continue
        if src not in adj: adj[src] = []
        for tgt in transitions.keys():
            if tgt in ['ROOT', 'start']: continue
            adj[src].append(tgt)

    queue = [('start', 0)]
    node_levels['start'] = 0
    visited = set(['start'])
    
    while queue:
        curr, lvl = queue.pop(0)
        for nxt in adj.get(curr, []):
            if nxt not in visited:
                visited.add(nxt)
                node_levels[nxt] = lvl + 1
                queue.append((nxt, lvl + 1))

    # ШАГ 2: Создаем ребра (связи)
    max_weight = max([w for trans in markov_db.values() for w in trans.values()] + [1])
    
    for src, transitions in markov_db.items():
        if src in ['_BANNED_', 'ROOT']: continue
        src_id = get_node_id(src)
        
        for tgt, weight in transitions.items():
            if tgt in ['ROOT']: continue
            # Чтобы корневой узел смотрелся красиво, скрываем его стрелки
            tgt_id = get_node_id(tgt)
            edge_width = 1 + (weight / max_weight) * 3
            edges.append({
                'from': src_id, 'to': tgt_id, 
                'value': weight, 'width': edge_width,
                'title': f'Вероятность: {weight}'
            })

    # ШАГ 3: Раскрашиваем шары в зависимости от их удаленности от Центра (уровня)
    nodes = []
    for name, n_id in nodes_dict.items():
        lvl = node_levels.get(name, 3) # По умолчанию глубокий субжанр
        
        if name == 'start':
            # ЯДРО: Центральный сияющий узел
            label = 'ДНК ЯДРО'
            size = 35
            bg_color, border_color, text_color = '#00e5ff', '#ffffff', '#000000'
            font_size = 14
        elif lvl == 1:
            # ОРБИТА 1: Основные жанры
            label = name.replace('_', ' ').upper()
            size = 25
            bg_color, border_color, text_color = '#ffffff', '#888888', '#000000'
            font_size = 12
        elif lvl == 2:
            # ОРБИТА 2: Субжанры
            label = name.replace('_', ' ').lower()
            size = 15
            bg_color, border_color, text_color = '#222222', '#555555', '#ffffff'
            font_size = 10
        else:
            # ОРБИТА 3+: Глубокие переходы (периферия)
            label = name.replace('_', ' ').lower()
            size = 10
            bg_color, border_color, text_color = '#111111', '#333333', '#888888'
            font_size = 8

        nodes.append({
            'id': n_id, 'label': label,
            'shape': 'circle', 'size': size,
            'color': {
                'background': bg_color, 'border': border_color, 
                'highlight': {'background': '#ff00e6', 'border': '#fff'},
                'hover': {'background': '#ff00e6', 'border': '#fff'}
            },
            'font': {'color': text_color, 'size': font_size, 'face': 'Montserrat', 'bold': True}
        })
        
    return nodes, edges

def check_auth(username, password):
    return username == ADMIN_LOGIN and password == ADMIN_PASS

def requires_auth(f):
    def decorated(*args, **kwargs):
        if not session.get('logged_in'): return redirect(url_for('login'))
        return f(*args, **kwargs)
    decorated.__name__ = f.__name__
    return decorated

COMMON_STYLE = """
<style>
    @import url('https://fonts.googleapis.com/css2?family=Montserrat:wght@400;600;900&display=swap');
    body { background-color: #080808; color: #a3a3a3; font-family: 'Montserrat', sans-serif; margin: 0; }
    .header { background: #000; border-bottom: 1px solid #1f1f1f; padding: 15px 40px; display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 100;}
    .header h1 { margin: 0; font-size: 22px; font-weight: 900; color: #fff; letter-spacing: 4px; }
    .header h1 span { color: #00e5ff; }
    .container { max-width: 1400px; margin: 30px auto; padding: 0 20px; }
    .card { background: #111; border: 1px solid #222; border-radius: 8px; padding: 25px; margin-bottom: 25px; box-shadow: 0 5px 20px rgba(0,0,0,0.8); }
    h2, h3 { margin-top: 0; font-weight: 600; color: #fff; text-transform: uppercase; font-size: 13px; letter-spacing: 2px; border-bottom: 1px solid #222; padding-bottom: 10px;}
    
    .btn { background: #1a1a1a; border: 1px solid #333; color: #fff; padding: 10px 20px; font-size: 11px; border-radius: 4px; cursor: pointer; text-decoration: none; font-weight: 600; transition: 0.2s; display: inline-block; text-transform: uppercase; letter-spacing: 1px;}
    .btn:hover { background: #333; border-color: #555; color: #fff;}
    .btn-primary { background: #fff; color: #000; border-color: #fff; }
    .btn-primary:hover { background: #ddd; }
    .btn-danger { color: #ff3366; border-color: #ff3366; background: transparent;}
    .btn-danger:hover { background: #ff3366; color: #fff; }
    
    table { width: 100%; border-collapse: collapse; }
    th, td { padding: 14px 10px; text-align: left; border-bottom: 1px solid #1a1a1a; font-size: 13px; }
    th { color: #666; font-size: 10px; letter-spacing: 1px;}
    tr:hover td { color: #fff; background: #0a0a0a; }
    code { background: #000; padding: 4px 6px; border-radius: 4px; font-family: monospace; color: #00e5ff; border: 1px solid #222;}
    
    input, textarea { width: 100%; padding: 12px; background: #000; border: 1px solid #333; color: white; border-radius: 4px; outline: none; font-family: inherit; font-size: 13px; transition: 0.2s;}
    input:focus, textarea:focus { border-color: #00e5ff; }
    
    .stat-row { display: flex; gap: 20px; margin-bottom: 20px; }
    .stat-box { flex: 1; background: #111; border: 1px solid #222; padding: 25px; border-radius: 8px; position: relative;}
    .stat-number { font-size: 36px; font-weight: 900; color: #fff; margin-top: 10px;}
    
    .pulse { position: absolute; top: 25px; right: 25px; width: 10px; height: 10px; background: #00e5ff; border-radius: 50%; box-shadow: 0 0 10px #00e5ff; animation: pulse-anim 2s infinite; }
    @keyframes pulse-anim { 0% {box-shadow: 0 0 0 0 rgba(0,229,255,0.7);} 70% {box-shadow: 0 0 0 10px rgba(0,229,255,0);} 100% {box-shadow: 0 0 0 0 rgba(0,229,255,0);} }
    
    #network-container { width: 100%; height: calc(100vh - 180px); background: #000; border-radius: 8px; border: 1px solid #222; }
    .log-container { height: 260px; overflow-y: auto; background: #000; border: 1px solid #222; padding: 15px; border-radius: 6px; font-family: monospace; font-size: 12px; color: #777; }
    .log-container div { margin-bottom: 5px; border-bottom: 1px dashed #111; padding-bottom: 5px; }
    .log-container div:first-child { color: #00e5ff; font-weight: bold; }
</style>
"""

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = ''
    if request.method == 'POST':
        if check_auth(request.form.get('username'), request.form.get('password')):
            session.permanent = True
            session['logged_in'] = True
            add_log("🔐 Авторизация администратора.")
            return redirect(url_for('admin_dashboard'))
        else: 
            time.sleep(1.5)
            error = 'ОШИБКА ДОСТУПА'
            add_log("⚠️ Неудачная попытка входа!")
        
    return f"""
    <!DOCTYPE html><html lang="ru"><head><meta charset="UTF-8"><title>LOGIN | REVRO MUSIC</title>{COMMON_STYLE}
    <style> body {{ display: flex; justify-content: center; align-items: center; height: 100vh; }} .login-card {{ width: 320px; border-top: 3px solid #00e5ff; }} input {{ text-align: center; margin-bottom: 15px;}} label {{font-size: 10px; color:#666; display:block; text-align:center; margin-bottom:5px;}}</style></head>
    <body>
        <div class="card login-card">
            <h2 style="text-align:center; margin-bottom: 30px; border:none; letter-spacing: 5px;">REVRO <span>MUSIC</span></h2>
            <form method="post">
                <label>ADMIN ID</label>
                <input type="text" name="username" required autocomplete="off">
                <label>SECRET KEY</label>
                <input type="password" name="password" required>
                <button type="submit" class="btn btn-primary" style="width: 100%; margin-top: 10px;">ВОЙТИ</button>
            </form>
            <div style="color:#ff3366; margin-top:15px; text-align:center; font-size:11px; font-weight:bold;">{error}</div>
        </div>
    </body></html>
    """

@app.route('/logout')
def logout():
    session.pop('logged_in', None); add_log("🔓 Сессия закрыта.")
    return redirect(url_for('login'))

@app.route('/actions/<action>')
@requires_auth
def quick_actions(action):
    if action == 'clear_mp3':
        cleaned = 0
        if os.path.exists(BASE_MUSIC_DIR):
            for d, _, files in os.walk(BASE_MUSIC_DIR):
                for f in files:
                    if f.endswith('.mp3'): os.remove(os.path.join(d, f)); cleaned += 1
        add_log(f"🧹 Кэш очищен. Удалено MP3: {cleaned}.")
    elif action == 'clear_logs':
        SYSTEM_LOGS.clear()
        add_log("🗑 Журнал очищен.")
    return redirect(url_for('admin_dashboard'))

@app.route('/')
@requires_auth
def admin_dashboard():
    users, id_col = get_all_users()
    cache_mb = get_cache_size()
    uptime = get_uptime()
    
    users_rows = ""
    for u in users:
        uid = u.get(id_col, '???')
        genre = str(u.get('genre', '—')).upper()
        bio_val = u.get('biorhythm', 0)
        biorhythm = "ВКЛ" if bio_val else "ВЫКЛ"
        
        users_rows += f"""
        <tr>
            <td><code>{uid}</code></td>
            <td><strong>{genre}</strong></td>
            <td style="color: {'#00e5ff' if bio_val else '#555'}; font-weight:bold;">{biorhythm}</td>
            <td style="text-align:right;"><a href="/edit/{uid}" class="btn">ИЗОЛЯТОР ДНК</a></td>
        </tr>
        """
    
    logs_html = "".join([f"<div>{html.escape(l)}</div>" for l in SYSTEM_LOGS])

    page_html = f"""
    <!DOCTYPE html><html lang="ru"><head><meta charset="UTF-8"><title>Revro Dashboard</title>{COMMON_STYLE}</head>
    <body>
        <div class="header">
            <h1>REVRO <span>MUSIC</span></h1>
            <a href="/logout" class="btn btn-danger">ВЫХОД</a>
        </div>
        <div class="container">
            <div class="stat-row">
                <div class="stat-box" style="flex: 1;">
                    <div class="pulse"></div>
                    <h3>Аудитория</h3>
                    <div class="stat-number">{len(users)} <span style="font-size:14px; color:#666;">юзеров</span></div>
                </div>
                
                <div class="stat-box" style="flex: 1;">
                    <h3>Аудио-Радар (Кэш)</h3>
                    <div class="stat-number" style="color: {'#ff4d4d' if cache_mb > 500 else '#fff'};">{cache_mb} <span style="font-size:14px; color:#666;">MB</span></div>
                    <div style="margin-top: 15px; display:flex; gap:10px;">
                        <a href="/actions/clear_mp3" class="btn" style="font-size:10px;">Очистить диск</a>
                        <a href="/actions/clear_logs" class="btn" style="font-size:10px;">Очистить логи</a>
                    </div>
                </div>

                <div class="stat-box" style="flex: 2;">
                    <h3>Глобальная Рассылка</h3>
                    <form action="/send" method="post" style="display:flex; gap:10px; margin-top:15px;">
                        <input type="text" name="message_text" placeholder="Анонс в Телеграм..." required style="flex:1;">
                        <button type="submit" class="btn btn-primary">ОТПРАВИТЬ ({len(users)})</button>
                    </form>
                </div>
            </div>

            <div class="stat-row">
                <div class="card" style="flex:2; margin:0;">
                    <h3>Реестр Слушателей</h3>
                    <table><tr><th>UID Телеграм</th><th>Стартовый Жанр</th><th>Биоритмы</th><th style="text-align:right;">Действия</th></tr>{users_rows}</table>
                </div>
                <div class="card" style="flex:1; margin:0;">
                    <h3>Терминал</h3>
                    <div class="log-container">{logs_html if logs_html else "<div style='border:none;'>Ожидание событий...</div>"}</div>
                </div>
            </div>
        </div>
    </body></html>
    """
    return page_html

@app.route('/edit/<int:user_id>', methods=['GET', 'POST'])
@requires_auth
def edit_user(user_id):
    profile, id_col = get_user_profile(user_id)
    if not profile: return "Пользователь не найден", 404
    
    if request.method == 'POST':
        update_data = {k: v for k, v in request.form.items() if k != id_col}
        if update_data: update_user_profile(user_id, update_data)
        return redirect(url_for('edit_user', user_id=user_id))

    form_fields = "".join([
        f'<div style="margin-bottom:15px;"><label>{key}</label><input type="text" {"disabled style=color:#555;" if key == id_col else f"name={key}"} value="{value}"></div>'
        for key, value in profile.items()
    ])

    nodes, edges = get_user_graph_data(user_id)

    page_html = f"""
    <!DOCTYPE html><html lang="ru"><head><meta charset="UTF-8"><title>DNA | {user_id}</title>{COMMON_STYLE}
    <script type="text/javascript" src="https://unpkg.com/vis-network/standalone/umd/vis-network.min.js"></script>
    </head>
    <body>
        <div class="header">
            <div style="display:flex; align-items:center; gap:20px;">
                <a href="/" class="btn">⬅ НАЗАД</a>
                <h1>ИЗОЛЯТОР ДНК</h1>
            </div>
            <code>{user_id}</code>
        </div>

        <div class="container" style="display: flex; gap: 20px; align-items: flex-start;">
            <div class="card" style="width: 250px; flex-shrink: 0;">
                <h3>База данных</h3>
                <form method="post">
                    {form_fields}
                    <button type="submit" class="btn btn-primary" style="width:100%; margin-top:10px;">СОХРАНИТЬ</button>
                </form>
            </div>

            <div class="card" style="flex: 1; padding: 0; position: relative;">
                <div style="padding: 20px; position:absolute; top:0; left:0; z-index:10; pointer-events:none;">
                    <h3 style="border:none; margin:0;">РАДИАЛЬНАЯ ТОПОЛОГИЯ ДНК</h3>
                </div>
                <div id="network-container"></div>
            </div>
        </div>

        <script type="text/javascript">
            var nodes_raw = {json.dumps(nodes)};
            var edges_raw = {json.dumps(edges)};
            var container = document.getElementById('network-container');
            
            var options = {{
                nodes: {{ shadow: {{ enabled: true, color: 'rgba(0, 229, 255, 0.2)', size: 15, x:0, y:0 }} }},
                edges: {{
                    color: {{ color: '#2a2a2a', highlight: '#00e5ff', hover: '#ff00e6' }},
                    arrows: {{ to: {{ enabled: true, scaleFactor: 0.5 }} }},
                    smooth: {{ type: 'continuous', roundness: 0.5 }}
                }},
                //  Физика ForceAtlas2 - Идеально выстраивает круговые (радиальные) орбиты вокруг тяжелого центра!
                physics: {{ 
                    solver: 'forceAtlas2Based',
                    forceAtlas2Based: {{
                        gravitationalConstant: -100,
                        centralGravity: 0.015,
                        springLength: 150,
                        springConstant: 0.08,
                        damping: 0.4,
                        avoidOverlap: 0.5
                    }},
                    minVelocity: 0.75 
                }},
                interaction: {{ hover: true }}
            }};
            
            var data = {{ nodes: new vis.DataSet(nodes_raw), edges: new vis.DataSet(edges_raw) }};
            var network = new vis.Network(container, data, options);
        </script>
    </body></html>
    """
    return page_html

async def async_broadcast(text, users_ids):
    success_count = 0
    if _bot:
        add_log(f"📣 Рассылка: '{text[:15]}...'")
        for uid in users_ids:
            try:
                await _bot.send_message(chat_id=int(uid), text=f"📢 <b>REVRO MUSIC:</b>\n\n{text}", parse_mode="HTML")
                success_count += 1
            except: pass
        add_log(f" Доставлено: {success_count} шт.")
    return success_count

@app.route('/send', methods=['POST'])
@requires_auth
def handle_broadcast():
    text = request.form.get('message_text')
    users, id_col = get_all_users()
    users_ids = [u[id_col] for u in users if u.get(id_col)] 
    
    success_count = 0
    if _loop and _bot and text and users_ids:
        future = asyncio.run_coroutine_threadsafe(async_broadcast(text, users_ids), _loop)
        success_count = future.result() 
        
    return f"""
    <body style="background:#080808; color:#fff; font-family:'Montserrat', sans-serif; text-align:center; padding-top:100px;">
        <h2 style="letter-spacing:4px; color:#00e5ff;">ОТПРАВЛЕНО</h2>
        <p style="color:#666; font-size:14px;">Доставлено {success_count} участникам.</p><br><br>
        <a href="/" style="background:#fff; color:#000; padding:10px 20px; text-decoration:none; border-radius:4px; font-weight:bold; font-size:12px;">В ПАНЕЛЬ</a>
    </body>
    """

def run_flask():
    app.run(host='0.0.0.0', port=8080, debug=False, use_reloader=False)

def start_web_admin(bot_instance, loop_instance):
    global _bot, _loop
    _bot, _loop = bot_instance, loop_instance
    add_log("🟢 Сервер Revro Music V3 запущен.")
    threading.Thread(target=run_flask, daemon=True).start()
    print("🌐 Revro Music Web-Admin запущен на http://localhost:8080")