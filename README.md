# TaskSync

Демонстрационный менеджер задач на FastAPI и Aiogram. Откройте веб-приложение, чтобы получить собственный список из восьми примеров на 24 часа. Регистрация не нужна. Задачи можно редактировать, искать, фильтровать и отмечать выполненными. Telegram подключается отдельно.

![Список задач в TaskSync](docs/screenshots/1440-main.png)

## Быстрый старт

Из корня репозитория в ветке `portfolio-demo` на Python 3.12 в Linux или macOS выполните

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m uvicorn backend.main:app --port 8010
```

Откройте [TaskSync](http://127.0.0.1:8010/). По умолчанию используется новая SQLite-база. Для локальной проверки не нужны Redis, токен или подключение к Telegram. Используйте только вымышленные задачи.

[Архитектура, тесты, Telegram и инструкция размещения](docs/DEMO.md) · [Мобильный экран](docs/screenshots/360-main.png) · [Снимки интерфейса](docs/screenshots)

[Памятка владельцу и сравнение облачных тарифов](docs/OWNER.md)

[Размещение на Render и Neon, подключение и откат webhook](docs/CLOUD.md) · [Конфигурация Render](render.yaml)

Версия P02.02 подготовлена к независимой приёмке. Публичное размещение и проверка действующего бота требуют отдельного согласования.
