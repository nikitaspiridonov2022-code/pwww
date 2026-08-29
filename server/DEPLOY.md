# Cryptogram Server — запуск

Сервер теперь объединяет:
- официальный Telegram Bot API для регистрации;
- API аккаунтов;
- группы и каналы;
- личные чаты по username;
- сообщения;
- WebSocket для новых сообщений;
- SQLite для простого запуска.

## 1. Создайте сервер

Проще всего развернуть репозиторий на Render или любом VPS с Python 3.11+.

Команда установки:

```bash
pip install -r server/requirements.txt
```

Запуск:

```bash
python server/cryptogram_bot.py
```

## 2. Переменные окружения

```text
TELEGRAM_BOT_TOKEN=НОВЫЙ_ТОКЕН_БОТА
BOT_USERNAME=ИмяБота
CREATOR_TELEGRAM_ID=ВАШ_TELEGRAM_ID
PORT=8080
```

Токен Telegram **не помещайте в APK, HTML или GitHub**.

## 3. После деплоя

Скопируйте публичный адрес, например:

```text
https://cryptogram-server.example.com
```

В Cryptogram откройте:

**Настройки → Сервер Cryptogram**

и вставьте этот адрес. Эта настройка доступна создателю.

## 4. Проверка

Откройте:

```text
https://ВАШ-ДОМЕН/health
```

Должен прийти JSON с `"ok": true`.

## 5. Что хранится на сервере

- аккаунты;
- номера Cryptogram;
- username;
- аватары (как данные профиля);
- Stars/Premium;
- группы и каналы;
- участники;
- сообщения;
- сессии регистрации.

Для серьёзного публичного запуска SQLite лучше заменить на PostgreSQL. API уже отделён от клиента, поэтому миграция базы не требует переделывать интерфейс приложения.
