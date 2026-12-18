"""Owner-only desktop tool. No network activity until a button is pressed."""

import http.client
import json
import re
import secrets


def post(host, path, data, headers=None):
    connection = http.client.HTTPSConnection(host, timeout=60)
    try:
        connection.request(
            "POST",
            path,
            body=json.dumps(data).encode(),
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        response = connection.getresponse()
        return response.status, json.loads(response.read(65536))
    finally:
        connection.close()


def manage(action, origin, name, token, secret, confirm):
    origin = origin.rstrip("/")
    name = name.lstrip("@")
    if not re.fullmatch(r"https://[a-z0-9-]+\.onrender\.com", origin):
        return "Проверьте HTTPS-адрес onrender.com без пути."
    if not re.fullmatch(r"[0-9]+:[a-zA-Z0-9_-]+", token):
        return "Проверьте формат токена."
    url = origin + "/telegram/webhook"

    def telegram(method, **data):
        status, body = post("api.telegram.org", f"/bot{token}/{method}", data)
        if status != 200 or not body.get("ok"):
            raise ValueError
        return body["result"]

    if telegram("getMe")["username"].lower() != name.lower():
        return "Имя и токен относятся к разным ботам. Операция отменена."
    info = telegram("getWebhookInfo")
    if info["url"] and info["url"] != url:
        return "У бота другой webhook. Изменения заблокированы."
    if action == "check":
        state = "Подключён" if info["url"] else "Не установлен"
        return f"{state}. В очереди: {info['pending_update_count']}. Последняя ошибка (Unix): {info.get('last_error_date','нет')}."
    if action == "set":
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", secret):
            return "Проверьте WEBHOOK_SECRET."
        if not confirm(
            f"Подключить @{name} к {origin}? Подтвердите, что это ваш демобот и polling остановлен."
        ):
            return "Отменено."
        # An empty object with the correct header reaches update validation.
        status, body = post(
            origin[8:],
            "/telegram/webhook",
            {},
            {"X-Telegram-Bot-Api-Secret-Token": secret},
        )
        if status != 422 or body.get("detail") != "Invalid update":
            return "Сервис не подтвердил секрет. Проверьте конфигурацию Render."
        telegram(
            "setWebhook",
            url=url,
            secret_token=secret,
            allowed_updates=["message", "callback_query"],
            max_connections=4,
            drop_pending_updates=False,
        )
    elif action == "delete":
        if not info["url"] or not confirm(
            f"Отключить webhook @{name} на {origin} с сохранением очереди?"
        ):
            return "Изменений нет."
        telegram("deleteWebhook", drop_pending_updates=False)
    else:
        raise ValueError
    current = telegram("getWebhookInfo")
    if current["url"] != (url if action == "set" else ""):
        return "Проверьте статус ещё раз."
    return "Webhook подключён." if action == "set" else "Webhook отключён."


def main():
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("TaskSync · Настройка демобота")
    fields = []
    for i, label in enumerate(["URL Render", "Имя бота", "TOKEN", "WEBHOOK_SECRET"]):
        ttk.Label(root, text=label).grid(row=i, column=0, padx=10, pady=6, sticky="w")
        entry = ttk.Entry(root, width=48, show="*" if i >= 2 else "")
        entry.grid(row=i, column=1, columnspan=3, padx=10, pady=6)
        fields.append(entry)

    def generate():
        fields[3].delete(0, tk.END)
        fields[3].insert(0, secrets.token_urlsafe(36))
        root.clipboard_clear()
        root.clipboard_append(fields[3].get())
        messagebox.showinfo(
            "TaskSync",
            "Новый секрет скопирован. Вставьте в Render, затем очистите буфер обмена.",
        )

    def click(action):
        try:
            result = manage(
                action,
                *(f.get().strip() for f in fields),
                lambda question: messagebox.askyesno(
                    "TaskSync", question, default="no"
                ),
            )
        except Exception:
            result = "Нет подтверждения операции. Проверьте сеть, токен и статус webhook перед повтором."
        messagebox.showinfo("TaskSync", result)

    ttk.Button(root, text="Создать секрет", command=generate).grid(
        row=4, column=0, padx=10, pady=12
    )
    for i, (label, action) in enumerate(
        [("Проверить", "check"), ("Подключить", "set"), ("Отключить", "delete")], 1
    ):
        ttk.Button(root, text=label, command=lambda a=action: click(a)).grid(
            row=4, column=i, pady=12
        )
    root.mainloop()


if __name__ == "__main__":
    main()
