@echo off
chcp 65001 >nul
title MusicBot LITE - Watchdog

echo  Активирую окружение...
if exist "venv\Scripts\activate" (
    call venv\Scripts\activate
) else (
    echo ⚠️ Внимание: Папка venv не найдена! Бот будет запущен через глобальный Python.
)


::  ЗАПУСКАЕМ API В ОТДЕЛЬНОМ ОКНЕ (чтобы логи не смешивались с ботом)
echo  Запускаю API-сервер для n8n...
start "MusicBot API (n8n)" cmd /k "uvicorn n8n_api:app --host 0.0.0.0 --port 8000"

:start
echo ==========================================
echo  Запуск бота: %date% %time%
echo ==========================================

:: Запускаем бота. Обычные логи идут на экран, а фатальные ошибки (stderr) пишутся в файл!
python bot.py 2>> crash_log.txt

:: Если код дошел до этой строчки — значит бот упал
echo.
echo  БОТ УПАЛ! Ошибка записана в crash_log.txt
echo  Перезапуск через 5 секунд...
echo [%date% %time%] Бот крашнулся и был перезапущен >> crash_log.txt
echo ------------------------------------------ >> crash_log.txt

:: Ждем 5 секунд, чтобы не спамить перезапусками, если ошибка циклическая
timeout /t 5 /nobreak >nul
goto start