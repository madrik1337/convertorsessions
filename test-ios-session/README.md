# Тестовые Telegram-iOS сессии

Контейнеры `telegram-data/`, собранные конвертором из Pyrogram‑сессий.
**Проверено в iOS Simulator на реальной сборке Telegram‑iOS 12.9 — обе сессии
залогинились, чаты синкаются** (см. [simulator-build.md](simulator-build.md)):

| папка | аккаунт | проверено |
|---|---|---|
| `telegram-data/` | первый тестовый аккаунт | ✅ логин + чаты |
| `telegram-data-<id>/` | второй тестовый аккаунт | ✅ логин + чаты |
| `saved-sessions/<account>-simulator-telegram-data/` | резервная копия первого аккаунта после синхронизации | — |

Сборка‑из‑нуля конвертора работает **без graft** — раньше «интерфейс не грузился»
из‑за нехватки метаданных постбокса и баз AccountManager; это починено
(`UserVersion=25`, `accounts-metadata/db` + `guard_db`, метаданные `t0`).

## Что внутри контейнера

```
telegram-data/
  .tempkey                                        (48 байт; скрытый файл!)
  account-<id>/postbox/db/db_sqlite               postbox: State(v25) + auth-ключ + метаданные
  account-<id>/postbox/media/                     (пусто; приложение заполнит)
  accounts-metadata/atomic-state                  JSON: запись аккаунта + backupData
  accounts-metadata/db/db_sqlite                  база AccountManager (shared data)
  accounts-metadata/guard_db/db_sqlite            guard-база (блокировка)
  accounts-metadata/{media,spotlight}/, temp/     (пусто)
```

`atomic-state` содержит атрибут **`backupData`** (`AccountBackupData`) — это
устройство‑независимый механизм, которым Telegram‑iOS сам переносит аккаунт между
установками. Постбокс не зашифрован (как на реальных устройствах), так что не
зависит от `.tempkey`.

> ⚠️ В папке есть **скрытый** файл `.tempkey` — при копировании включай скрытые
> файлы (в архиве `telegram-data.zip` он уже внутри).

## Куда класть на устройстве

Контейнер нужно положить как `telegram-data` в **app‑group контейнер** Telegram
(`group.ph.telegra.Telegraph`). Приложение должно быть **закрыто** во время замены,
и заменять надо **всю** папку `telegram-data`.

### Вариант A — iOS Simulator (проще всего, без джейлбрейка; у тебя есть Mac)

1. Установи Telegram в симулятор (из App Store в симуляторе или .app), запусти
   и **выйди из аккаунта** (чтобы контейнер создался, но был пустой), закрой приложение.
2. Найди app‑group контейнер:
   ```bash
   # заменит telegram-data во всех app-group контейнерах, где он есть
   find ~/Library/Developer/CoreSimulator/Devices \
        -type d -name telegram-data -path '*AppGroup*'
   ```
3. Замени найденную папку на нашу (симулятор и Telegram закрыты):
   ```bash
   TARGET="<путь_из_шага_2>"
   rm -rf "$TARGET"
   cp -R "telegram-data" "$TARGET"
   ```
4. Запусти Telegram в симуляторе — должен войти в первый тестовый аккаунт.

### Вариант B — джейлбрейк‑устройство (Filza / SSH)

1. Filza → `/var/mobile/Containers/Shared/AppGroup/` → найди контейнер с папкой
   `telegram-data` (там же лежит `Telegram.app`‑группа).
2. Закрой Telegram, замени `telegram-data` целиком на нашу папку, права `mobile:mobile`.
3. Открой Telegram.

### Вариант C — обычный (не‑джейлбрейк) iPhone

Прямого доступа к app‑group контейнеру у обычного iPhone нет. Практичные пути:
Sideloadly/AltStore со сборкой Telegram, которая шарит контейнер через iTunes
File Sharing, либо восстановление из модифицированного бэкапа — это сложнее,
симулятор быстрее для проверки.

## Что починено в этой сборке

По твоему фидбеку («интерфейс не грузится») я сравнил мою минимальную сборку с
твоей реальной сессией и добавил то, чего не хватало:

- метаданные постбокса `t0`: **`UserVersion=25`** (чтобы `openPostbox` считал базу
  существующей v25, а не «свежей»), `TransactionStateVersion`, `MasterClientId`,
  `RemoteContactCount` — как на реальном устройстве;
- **`accounts-metadata/db/db_sqlite`** и **`guard_db/db_sqlite`** (собственные базы
  AccountManager) — раньше был только `atomic-state`;
- пустые каталоги `postbox/media`, `accounts-metadata/media|spotlight`, `temp`.

Эти фиксы **подтверждены**: сборка‑из‑нуля грузит интерфейс и логинится
(проверено в симуляторе на двух разных аккаунтах). `--template` больше не нужен.

## Запасной вариант (graft) — если попадётся edge‑case

На всякий случай остаётся `--template`: вживить конвертированный ключ прямо в
структуру заведомо рабочей `telegram-data` (каркас 1:1). Обычно не требуется.

```bash
python -m tgsessionconv to-ios <сессия> -o ./out-grafted \
    --template /путь/к/распакованной/telegram-data
```
