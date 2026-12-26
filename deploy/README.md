# Живой город на своём сервере

Снаружи виден только Caddy: он сам получает сертификат HTTPS и передаёт запросы приложению. Весь город закрыт одним паролем.

Нужны: сервер с Linux, от 1 ГБ памяти, [Docker с Compose](https://docs.docker.com/engine/install/) и домен.

## Запуск

1. **Домен.** Создайте A-запись, которая ведёт на адрес сервера. Откройте на сервере порты 80 и 443, остальные, кроме SSH, закройте.

2. **Код.**

   ```bash
   git clone https://github.com/PollyDrive/capsim.git && cd capsim
   docker build -f deploy/Dockerfile -t capsim-live .
   ```

3. **Пароль.** Команда спросит его дважды и напечатает строку `CAPSIM_PASSWORD_HASH=...`. Нужно не меньше 12 знаков.

   ```bash
   docker run --rm -it capsim-live python -m capsim.live.auth
   ```

4. **Настройки.** Впишите в файл домен и полученную строку.

   ```bash
   cp deploy/.env.example deploy/.env && chmod 600 deploy/.env
   nano deploy/.env
   ```

5. **Старт.**

   ```bash
   docker compose -f deploy/compose.yml up -d
   ```

Через минуту город откроется по адресу `https://ваш-домен`.

## Дальше

- **Обновить:** `git pull && docker compose -f deploy/compose.yml up -d --build`. Идущий мир при этом начнётся заново.
- **Сменить пароль:** повторите шаг 3, замените строку в `deploy/.env` и выполните шаг 5. Все прежние входы закроются.
- **Посмотреть ошибки:** `docker compose -f deploy/compose.yml logs --tail 50 app`
- **Обновить библиотеки:** `cd deploy && uv pip compile requirements.in --upgrade --python-version 3.13 --python-platform linux --generate-hashes -o requirements.txt`

## Как это защищено

- Без пароля доступны только страница входа и `/healthz`.
- После 5 неверных паролей адрес ждёт 15 минут. Вход действует 30 дней.
- Все вошедшие равны: каждый может менять законы и погоду и начать новый мир.
- На диске остаются записи 20 последних миров.

Файл `docker-compose.yml` в корне проекта для работы на своём компьютере. На сервере его не запускайте: у старого API на порту 8000 нет входа.
