# Вход GitHub Search

Voyager передаёт элементы массива items в Compass. Сохранять только нужные поля.

| Поле GitHub | Поле Atlas | Правило |
|---|---|---|
| private | фильтр | только false, visibility при наличии должна быть public |
| commit_sha | commit_sha | необязательное поле обогащения, 40 строчных шестнадцатеричных символов |
| id | repo_id | положительное целое |
| full_name | full_name | непустое имя владельца и проекта |
| html_url | html_url | HTTPS, хост github.com, путь проекта |
| description | description | строка или null |
| stargazers_count | stars | целое от нуля |
| pushed_at | pushed_at | время UTC или null |

Лишние поля допустимы. Ошибка обязательного поля отклоняет запись с названием поля и причиной. Повтор repo_id в одной партии учитывается один раз. Время наблюдения назначает Atlas.
