# CallSpeech

Windows-клиент для отдельного раздела «Микрофоны» в CallMind.

## Что делает

- выбирает один из микрофонов Windows;
- локально определяет начало и конец речи;
- не отправляет непрерывный поток и фоновую тишину;
- формирует WAV-фрагменты 16 кГц, mono, PCM 16-bit;
- получает из CallMind длительность паузы окончания фрагмента (по умолчанию 4 секунды);
- допускает техническое разбиение длинной речи: CallMind объединяет соседние фрагменты точки в один разговор;
- сохраняет очередь в `%LOCALAPPDATA%\CallSpeech\Queue` при отсутствии сети;
- повторяет отправку с увеличивающимся интервалом;
- удаляет локальный WAV после подтверждённого приёма сервером;
- хранит токен устройства с помощью Windows DPAPI;
- работает в системном трее и поддерживает автозапуск текущего пользователя.

## Подключение

1. В CallMind откройте «Инструменты → Микрофоны».
2. Создайте точку и нажмите «Получить код».
3. В CallSpeech укажите адрес CallMind и одноразовый код.
4. Выберите микрофон и нажмите «Начать запись».

Повторная выдача кода в CallMind отзывает прежний токен устройства.

## Сборка

```powershell
dotnet restore CallSpeech/CallSpeech.csproj
dotnet run --project CallSpeech.SelfTest/CallSpeech.SelfTest.csproj -c Release
dotnet publish CallSpeech/CallSpeech.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -o dist/CallSpeech
```

Результат: `dist/CallSpeech/CallSpeech.exe`.

При выпуске версии GitHub Actions собирает этот EXE и прикрепляет его к GitHub Release. Раздел «Микрофоны» скачивает файл текущей версии через защищённый маршрут CallMind; при необходимости адрес можно переопределить переменной `CALLSPEECH_DOWNLOAD_URL`.

Текущая версия клиента: 1.1.1. Ошибки запуска сохраняются в `%LOCALAPPDATA%\CallSpeech\crash.log`, рабочий журнал — в `callspeech.log`.

