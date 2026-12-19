# SelfShare MCP

Share files, static sites and videos through MCP on your own domain. Self-hosted, with an optional Kinescope integration.

Попросите агента опубликовать отчёт, файл или статический сайт через MCP. Получатель открывает ссылку без регистрации. Артефакты хранятся на вашем сервере. Ссылка по умолчанию действует 30 дней, ещё 30 дней файл доступен для продления.

Каждому агенту можно выдать отдельные права. Агент с правами `publish` и `update` может менять **любую** активную публикацию. Токены и полные ссылки с ключом нельзя помещать в Git, журналы и скриншоты.

## Как выглядит кабинет

![Список публикаций, сроки доступа, размеры и входы](share/about_ui/catalog.webp)

| Проекты с миниатюрами | Видеотека |
| --- | --- |
| ![Обложки публикаций](share/about_ui/tiles.webp) | ![Плитки с обложками Kinescope](share/about_ui/videos.webp) |
| **Загрузка без агента** | **Статистика** |
| ![Выбор файла или папки](share/about_ui/upload.webp) | ![Открытия по дням](share/about_ui/stats.webp) |

На скриншотах демонстрационные данные. В кабинете можно загрузить файл, архив или папку, скопировать ссылку, заменить содержимое по старому адресу и отозвать доступ. У новых ссылок 22 случайных символа Base64url. При экспорте из MacShot используется имя файла, которое задаёт клиент.

Для карточек ссылок отдельный контейнер без сети делает снимок статического сайта или первой страницы PDF. Для сайта можно указать свою обложку в файле `cover.webp`, `cover.png` или `cover.jpg` рядом с `index.html`. Миниатюры могут попасть в кэш мессенджера и остаться там после отзыва ссылки.

## Установка

Нужны Linux, Docker Compose с BuildKit, домен с HTTPS и Caddy в общей сети Docker `edge`. На чистом сервере создайте сеть командой `docker network create edge` и подключите к ней Caddy с постоянным внутренним IP. Порты приложения наружу не открывайте.

1. В отдельной рабочей копии замените `share.example.org` на свой домен в шаблонах Caddy, приложении, навыках и клиентах. В `deploy/render-caddy.sh` замените также вариант с экранированными точками. Сохраните изменения локально, перед сборкой проверьте результат рендера.
2. Выполните `cp .env.example .env && chmod 600 .env`. Впишите в `.env` свой `SHARE_PUBLIC_BASE_URL` с HTTPS и точный IP Caddy в `SHARE_MCP_TRUSTED_PROXIES` и `SHARE_TRUSTED_PROXIES`. Для подробного отчёта здоровья задайте случайный `HEALTHZ_TOKEN`. Адрес репозитория для страницы `/about/` можно указать в `SHARE_PROJECT_URL`.
3. Соберите образ. На первой установке создайте отдельный ключ шифрования ссылок и сохраните его резервную копию в защищённом месте.

```sh
docker compose config --quiet
docker compose build web renderer
docker volume create share_link_keys
docker run --rm --network none --user 0 -v share_link_keys:/run/share-link-vault selfshare:local python -m share.link_vault init-key --path /run/share-link-vault/link.key
docker compose up -d --wait
```

4. Получите конфигурацию командой `sh deploy/render-caddy.sh off`, подключите её в Caddy, проверьте конфигурацию и перезагрузите прокси. Убедитесь, что `/healthz` отвечает. Отключите запись полных URL в журналах прокси.
5. В приватном терминале выполните `docker compose exec mcp python -m share.tokens issue --label agent --scope publish --scope status`. Токен показывается один раз. Подключите Streamable HTTP по адресу `https://share.example.org/mcp` со своим доменом и заголовком `Authorization: Bearer <token>`. Для загрузки используйте [навык публикации](.agents/skills/share-publish/SKILL.md). Проверьте работу на синтетическом файле.

## Кабинет и видео

Для единственного владельца и его доверенных агентов можно включить `SHARE_OWNER_ENABLED=true` и режим `shared`, применить конфигурацию `sh deploy/render-caddy.sh shared` и пересоздать сервисы. Отдельному токену владельца нужны права `admin_login` и все обычные права управления. До выдачи прав публикации сторонним авторам изолируйте кабинет и его API на отдельном хосте. Сессия владельца действует 14 дней.

Видео выключено по умолчанию. [Брокер Kinescope](docs/video-provider.md) позволяет отправлять видео напрямую провайдеру. Для [MacShot](https://github.com/sw33tLie/macshot) есть [локальный адаптер](mac/ShareAgent/README.md). Для другого провайдера потребуется адаптировать брокер, загрузчик и плеер.

## Разработка

Запуск тестов через `uv run --frozen pytest -q`. Статические сайты используют относительные ссылки и работают без JavaScript. Для тестов и демонстраций используйте вымышленные материалы.

[MIT](LICENSE) · [Лицензии шрифтов и иконок](share/owner_ui/LICENSES.txt)
