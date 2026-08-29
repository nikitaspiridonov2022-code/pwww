# Cryptogram — регистрация через бота

В архив добавлен экран регистрации по номеру и сервер регистрации через Telegram-бота.

## Как работает

1. Пользователь открывает Cryptogram.
2. На первом запуске появляется экран «Номер телефона».
3. Кнопка «Получить номер в боте» открывает Telegram-бота.
4. Пользователь отправляет `/getnumber`.
5. Бот выдаёт **виртуальный номер Cryptogram**, одноразовый код и код сессии.
6. Пользователь вводит их в приложении.
7. API проверяет данные и приложение создаёт аккаунт с **500 ⭐**.
8. После регистрации обычный пользователь не может изменить номер.

> Это виртуальные номера Cryptogram, а не реальные номера мобильных операторов и не номера для получения SMS от Telegram.

## Запуск бота/API

Нужен Python 3.9+.

Linux/macOS:

```bash
export TELEGRAM_BOT_TOKEN='ТОКЕН_ИЗ_BOTFATHER'
export BOT_USERNAME='ИмяТвоегоБота'
python3 cryptogram_bot.py
```

Windows PowerShell:

```powershell
$env:TELEGRAM_BOT_TOKEN='ТОКЕН_ИЗ_BOTFATHER'
$env:BOT_USERNAME='ИмяТвоегоБота'
python cryptogram_bot.py
```

API будет слушать порт `8080`.

## Подключение приложения к API

В `app/src/main/assets/cryptogram.html` укажи адрес сервера:

```js
const CRYPTOGRAM_API_BASE = 'https://ТВОЙ-ДОМЕН';
const CRYPTOGRAM_BOT_URL = 'https://t.me/ИмяТвоегоБота';
```

Токен Telegram-бота **не помещай в APK или HTML**. Он должен находиться только на сервере в `TELEGRAM_BOT_TOKEN`.
