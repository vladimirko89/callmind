# Обновление Callmind и AnythingLLM

Каждый релиз содержит `release-manifest.json` с версией Callmind и закреплённым
образом AnythingLLM. Версия движка меняется только при проверенном обновлении
манифеста. Обновление образа Callmind само по себе не обновляет Compose.

## Условия

На сервере нужны Bash, Python 3, Git с настроенным `origin` репозитория
Callmind и Docker Compose с поддержкой `--wait` и нескольких `--env-file`.
В каталоге развёрнутого проекта должны находиться `.env` и основной Compose
с сервисами `postgres`, `call-analytics`, `call-worker`. Укажите
`ANYTHINGLLM_JWT_SECRET` в `.env`. Для уже работающей базы сохраните текущие
`ANYTHINGLLM_URL`, `ANYTHINGLLM_API_KEY`, `ANYTHINGLLM_WORKSPACE` и том
AnythingLLM. Первичное создание пространства и ключа выполняется вручную
по [инструкции](knowledge-base.md).

## Запуск

Получите `update-callmind.sh` из нужного тега Callmind и запустите в каталоге
проекта:

```bash
git fetch origin tag v3.9.10
git show v3.9.10:update-callmind.sh > /tmp/update-callmind.sh
bash /tmp/update-callmind.sh v3.9.10
```

Для другого имени основного Compose задайте `CALLMIND_COMPOSE_FILE`.
Скрипт сохраняет PostgreSQL и том запущенного AnythingLLM в `backups/`,
загружает закреплённые образы и запускает сервисы с дополнительным Compose.
Миграции Callmind выполняются при старте контейнера. Используйте
`.callmind-current.env` и `.callmind-releases/<версия>/knowledge.yml`
при последующих командах Compose, как показано в выводе скрипта.

При ошибке скрипт останавливается. Перед откатом проверьте журналы и
восстановите согласованные копии БД и хранилища при необходимости.
Автоматический откат миграций не выполняется. После обновления проверьте
загрузку тестового документа и ответ в чате базы знаний.
