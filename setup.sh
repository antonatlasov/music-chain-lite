#!/bin/bash

echo " Активирую окружение..."
if [ -d "venv" ]; then
    source venv/bin/activate
else
    echo " Внимание: Папка venv не найдена! Бот будет запущен через глобальный Python."
fi

#  УБИВАЕМ СТАРЫЙ API И ЗАПУСКАЕМ НОВЫЙ В ФОНЕ
echo "Запускаю API-сервер для n8n в фоне..."
pkill -f "uvicorn n8n_api:app" 2>/dev/null
nohup uvicorn n8n_api:app --host 0.0.0.0 --port 8000 > n8n_api_log.txt 2>&1 &

while true; do
    echo "=========================================="
    echo "Запуск бота: $(date)"
    echo "=========================================="
    
    python3 bot.py 2>> crash_log.txt
    
    echo ""
    echo " БОТ УПАЛ! Ошибка записана в crash_log.txt"
    echo "Перезапуск через 5 секунд..."
    echo "[$(date)] Бот крашнулся и был перезапущен" >> crash_log.txt
    echo "------------------------------------------" >> crash_log.txt
    
    sleep 5
done