# Локальный отбор положений

AnythingLLM ищет похожие фрагменты. CallMind группирует повторные пары по источникам, версиям и перекрытию цитат, затем присваивает предварительную категорию. Различающиеся числа и отрицания в близких формулировках получают высокий приоритет. Неясные случаи остаются в категории «Требует внимания». Похожие и повторные пары доступны через фильтр.

Категории являются подсказками. Руководитель может открыть исходники и вручную запустить облачное подтверждение. Массовое подтверждение берёт приоритетные пары без дублей. Похожие пары можно отправить по одной.

## Дополнительная локальная модель

По умолчанию работают правила CallMind. Для более сложных формулировок можно подключить собственный локальный Ollama. Модель анализирует неопределённые пары. При ошибке пара остаётся в категории «Требует внимания».

После обновления до 3.9.18 из каталога проекта запустите дополнительный сервис. В примере используется стандартный Compose-файл проекта.

~~~bash
docker compose --env-file .env --env-file .callmind-current.env \
  -f docker-compose.yml -f .callmind-releases/v3.9.18/knowledge.yml \
  --profile knowledge --profile knowledge-local-ai up -d knowledge-ollama

docker compose --env-file .env --env-file .callmind-current.env \
  -f docker-compose.yml -f .callmind-releases/v3.9.18/knowledge.yml \
  --profile knowledge --profile knowledge-local-ai exec knowledge-ollama ollama pull qwen2.5:7b
~~~

Добавьте в `.env` проекта

~~~dotenv
KNOWLEDGE_LOCAL_MODEL_URL=http://knowledge-ollama:11434
KNOWLEDGE_LOCAL_MODEL=qwen2.5:7b
~~~

Пересоздайте worker с теми же Compose-файлами

~~~bash
docker compose --env-file .env --env-file .callmind-current.env \
  -f docker-compose.yml -f .callmind-releases/v3.9.18/knowledge.yml \
  --profile knowledge --profile knowledge-local-ai up -d --force-recreate call-worker
~~~

В разделе «База знаний → Проверка базы» нажмите «Повторить локальный отбор». Он не отправляет пары облачному ИИ. Загрузка модели требует доступа к интернету и свободного места. Для работы модели нужны ресурсы CPU и RAM либо настроенный GPU. При необходимости задайте `KNOWLEDGE_OLLAMA_IMAGE` с проверенным образом. Для своего сервера разрешены адреса localhost и host.docker.internal. Отключите облачные функции на самом сервере Ollama.
