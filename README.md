# convertorsessions

Конвертор сессий Telegram, написанный **с нуля**: переносит авторизацию между
форматами **Pyrogram / Kurigram**, **Telethon**, **mtcute**, **Telegram Desktop (`tdata`)** и
**Telegram‑iOS** — в любом направлении. Плюс нативное macOS‑приложение, которое в
один клик конвертирует сессию и запускает её в iOS Simulator.

Все форматы восстановлены прямым реверс‑инжинирингом исходников официальных
клиентов (tdesktop, Telegram‑iOS, Pyrogram/Kurigram, Telethon, mtcute), **без** заимствования
готовых конверторов. Ядро — **без сторонних зависимостей**: только стандартная
библиотека Python (встроены AES‑IGE, AES‑CBC и полноценный SQLCipher v4 для баз iOS).

```
                ┌─ Pyrogram (.session / string)
                ├─ Telethon (.session / string)      ←  любой формат
                ├─ mtcute (.session / string)
  convertor ────┤                                        в любой
                ├─ Telegram Desktop (tdata/)
                └─ Telegram-iOS (account container)
```

## Возможности

- **Двусторонняя конвертация** любого формата в любой (матрица 8×8, автоопределение входа).
- Форматы: `pyrogram`, `pyrogram-string`, `telethon`, `telethon-string`, `mtcute`,
  `mtcute-string`, `tdata`, `ios`.
- **Zero‑dependency** ядро (опционально `cryptography` для скорости AES).
- **iOS**: собирает валидный контейнер `telegram-data` (postbox + `accounts-metadata`
  + `backupData`), проверенный на реальной сборке Telegram‑iOS.
- **GUI‑приложение** (`SessionConverterApp/`) — drag‑and‑drop сессии → запуск в симуляторе.

## Быстрый старт (CLI)

```bash
python3 -m tgsessionconv formats                                  # список форматов
python3 -m tgsessionconv inspect  account.session                 # показать поля (автоопределение)
python3 -m tgsessionconv convert  account.session ./out --to tdata
python3 -m tgsessionconv convert  account.session ./ios  --to ios --user-id 12345
python3 -m tgsessionconv convert  ./tdata  out.txt --to telethon-string
python3 -m tgsessionconv convert  account.session client.session --to mtcute
```

Флаги: `--from` (по умолчанию `auto`), `--passcode`/`--out-passcode` (tdata),
`--api-id` (pyrogram), `--user-id` (Telethon‑сессии не содержат user_id),
`--template <telegram-data>` (graft для iOS), `--encrypt-postbox`.

При конвертации переносится основной ключ авторизации и номер дата-центра.
В mtcute нет `api_id` Pyrogram. При экспорте в Pyrogram его можно указать через
`--api-id`. Если исходная сессия не содержит ID пользователя, передайте
`--user-id`, когда этот ID нужен целевому клиенту.

Перед перезаписью закройте клиент, который использует файл сессии.
Конвертор заменяет SQLite-файл или текстовую сессию только после успешной
записи временного файла. Если рядом с файлом остался журнал SQLite,
конвертор остановится, чтобы сохранить данные.

Зависимостей нет. Для скорости AES: `pip install -e ".[fast]"`.

## GUI — SessionConverter.app

Перетащил сессию (файл/папку/`.zip`) → одна кнопка → конвертация в Telegram‑iOS +
загрузка в симулятор + запуск. Если Telegram уже открыт — закрывает, подменяет
сессию, открывает заново.

```bash
cd SessionConverterApp && ./build.sh && open SessionConverter.app
```

Подробнее — [SessionConverterApp/README.md](SessionConverterApp/README.md).

## Тест в iOS Simulator

Device‑`.ipa` в симуляторе не запускается — нужна simulator‑сборка Telegram‑iOS.
Полный проверенный рецепт (сборка из исходников `debug_sim_arm64`, установка,
подкладывание сессии) — [test-ios-session/simulator-build.md](test-ios-session/simulator-build.md)
и скрипт [test-ios-session/install-to-simulator.sh](test-ios-session/install-to-simulator.sh).

## Проверено вживую

- **`get_me()`** через сконвертированные сессии возвращает корректный аккаунт.
- **iOS**: две разные Pyrogram‑сессии сконвертированы в iOS и **залогинились на
  реальной сборке Telegram‑iOS 12.9 в симуляторе** — интерфейс грузится, чаты
  синкаются.
- Автотесты: `python3 tests/test_convert.py` (без зависимостей).

## Как устроены форматы

Подробная побайтовая документация всех форматов (Pyrogram/Telethon/mtcute SQLite и string,
контейнер tdesktop `TDF$` + AES‑IGE, Telegram‑iOS postbox/PostboxEncoder/NSKeyedArchiver/
SQLCipher/`backupData`) — в [docs/FORMATS.md](docs/FORMATS.md).

## Структура репозитория

```
tgsessionconv/          Python-пакет конвертора
  model.py              TelegramSession — нейтральное представление
  formats.py            реестр: автоопределение + convert любой→любой
  aes_ige.py            AES-256 IGE/CBC (cryptography → быстрый путь, иначе чистый Python)
  crypto.py             prepareAES_oldmtp, EncryptLocal/DecryptLocal, CreateLocalKey
  qt.py / tdf.py        QDataStream + контейнер TDF$ (tdesktop)
  pyrogram_session.py / telethon_session.py   чтение/запись Pyrogram и Telethon
  mtcute_session.py     чтение/запись mtcute (sqlite-хранилище + строка)
  tdata.py              Telegram Desktop tdata
  nskeyedarchiver.py    NSKeyedArchiver (сверен с Foundation)
  postbox.py            PostboxEncoder + murMurHashString32 (сверен с C)
  sqlcipher_lite.py     чистый Python SQLCipher v4 (сверен с настоящим движком)
  sqlcipher_db.py       слой SQLCipher (lite по умолчанию; опц. биндинг/CLI)
  telegram_ios.py / ios_postbox.py   сборка/чтение контейнера Telegram-iOS
  cli.py / __main__.py  консольный интерфейс
tests/                  автотесты
docs/FORMATS.md         детальная документация форматов
SessionConverterApp/    macOS-приложение (SwiftUI): drag-and-drop → симулятор
test-ios-session/       гайды и скрипты по тесту в iOS Simulator
```

## Безопасность

Файлы сессий (`.session`, `telegram-data/`, `telegram-data.zip` и т.п.) содержат
**MTProto auth‑ключи = полный доступ к аккаунту** и **исключены** из репозитория
(`.gitignore`). Не коммить реальные ключи. Используй инструмент только со своими
аккаунтами или теми, на доступ к которым у тебя есть разрешение.

## Контрибьюторы

- [@kxpka](https://github.com/kxpka) добавил поддержку SQLite и строковых сессий mtcute в [PR #2](https://github.com/madrik1337/convertorsessions/pull/2).
- [@0xnwlpr](https://github.com/0xnwlpr) открыл [PR #1](https://github.com/madrik1337/convertorsessions/pull/1) с поддержкой отдельных файлов iOS `atomic-state`. Автор коммита — [@threefours](https://github.com/threefours).

## Дисклеймер

Содержит факты форматов, восстановленные из открытых исходников Telegram Desktop,
Telegram‑iOS, Pyrogram/Kurigram, Telethon и mtcute; чужой код не копировался дословно.
Логотип/бинарь Telegram не входят в репозиторий.
