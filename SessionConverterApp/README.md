# SessionConverter.app

Нативное macOS-приложение (SwiftUI): перетащи сессию → одна кнопка → она
конвертируется в Telegram-iOS и **загружается в симулятор с запуском** клиента.
Если Telegram в симуляторе уже открыт — закрывает его, подменяет сессию и
открывает заново (без переустановки).

Обёртка над нашим Python-конвертором (`tgsessionconv`) + `xcrun simctl`.

## Сборка

```bash
./build.sh          # -> SessionConverter.app
open SessionConverter.app
```

Требуется Xcode/Swift (для компиляции). Приложение не в песочнице (ему нужно
запускать `xcrun`/`python3`).

## Использование

1. Перетащи в окно **сессию**: `.session` (Pyrogram/Telethon), строковую сессию
   (в `.txt`), папку `tdata`, папку `telegram-data`, или `.zip`/`.ipa` с любым из
   этого внутри (приложение само найдёт сессию в архиве).
   Либо нажми **Choose file/folder…**.
2. Нажми **Convert & Launch in Simulator**.
3. В логе видно шаги; по завершении Telegram в симуляторе открыт под этим аккаунтом.

**Clean reinstall** — переустановить Telegram перед подменой (медленнее, на случай
залипшего состояния). Обычно не нужно.

## Что делает под капотом

1. `python3 -m tgsessionconv convert <вход> <tmp> --to ios` (автоопределение формата входа).
2. Находит/загружает booted-симулятор; ставит Telegram.app, если ещё не стоит.
3. Если клиент запущен — `simctl terminate`.
4. Находит app-group контейнер (`simctl get_app_container … groups`), подменяет
   `telegram-data`, `simctl launch`.

## Настройки (кнопка ⚙︎)

| поле | по умолчанию |
|---|---|
| Simulator Telegram.app | `/Users/testpc/tg-ios-sim/sim-app/Payload/Telegram.app` |
| Bundle id | `org.edf590f23f2b.Telegram` |
| Converter dir (tgsessionconv) | `/Users/testpc/ultraconvertorsessions` |
| python3 | `/opt/homebrew/bin/python3` |

> `Telegram.app` — это **simulator-сборка** (см. `../test-ios-session/simulator-build.md`).
> Device-`.ipa` в симуляторе не запускается.

## Headless (для скриптов/тестов)

```bash
./SessionConverter.app/Contents/MacOS/SessionConverter --cli /путь/к/account.session
```
Прогоняет тот же конвейер и печатает лог; код возврата 0/1.
