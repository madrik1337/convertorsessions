# tgsessionconv

Конвертор сессий Telegram, написанный **с нуля**: переносит авторизацию между
форматами **Pyrogram / Kurigram**, **Telethon**, **Telegram Desktop (`tdata`)** и
**Telegram‑iOS** — в любом направлении.

Все форматы восстановлены прямым реверс‑инжинирингом исходников официальных
клиентов (tdesktop, Telegram‑iOS, Pyrogram/Kurigram, Telethon), а **не**
заимствованием готовых конверторов. **Сторонних зависимостей нет вообще** —
только стандартная библиотека: встроены AES‑IGE, AES‑CBC и полноценный
**SQLCipher v4** (для баз iOS), плюс `hashlib` для PBKDF2/SHA/MD5.
`cryptography` — опциональный быстрый AES‑бэкенд (не обязателен).

```
                ┌─ Pyrogram (.session / string)
                ├─ Telethon (.session / string)      ←  любой
  tgsessionconv ┤                                       в любой
                ├─ Telegram Desktop (tdata/)
                └─ Telegram-iOS (account container)
```

Поддерживаемые форматы (id): `pyrogram`, `pyrogram-string`, `telethon`,
`telethon-string`, `tdata`, `ios`. Все читаются и записываются.

---

## Установка

Зависимостей нет. Достаточно склонировать репозиторий и запускать модуль:

```bash
python -m tgsessionconv --help
```

Опционально (ускорение AES и установка консольной команды `tgsessionconv`):

```bash
pip install -e ".[fast]"
```

Требуется Python ≥ 3.8.

---

Запись сессий **iOS** тоже работает «из коробки» — SQLCipher реализован на чистом
Python. При желании можно переключить бэкенд SQLCipher на внешний
(`$TGSESSIONCONV_SQLCIPHER_BACKEND=binding|cli|lite`; по умолчанию `lite`):
`binding` — пакет `sqlcipher3`/`pysqlcipher3`, `cli` — бинарь `sqlcipher`
(`$TGSESSIONCONV_SQLCIPHER` или PATH). Обычно это не нужно.

## Использование

### Универсальная конвертация (любой формат → любой)

```bash
# вход определяется автоматически; формат выхода задаётся --to
python -m tgsessionconv convert account.session ./out --to tdata
python -m tgsessionconv convert account.session out.txt --to telethon-string
python -m tgsessionconv convert ./tdata        ./ios  --to ios   --user-id 12345  # iOS — без зависимостей
python -m tgsessionconv convert "1BJ...строка" acc.session --to pyrogram --api-id 2040
python -m tgsessionconv formats   # список id форматов
```

Флаги: `--from` (по умолчанию `auto`), `--passcode`/`--out-passcode` (для tdata),
`--api-id` (для pyrogram), `--user-id` (Telethon‑сессии не содержат user_id — его
можно подставить).

### Посмотреть содержимое сессии

```bash
python -m tgsessionconv inspect my_account.session
# или строковую сессию:
python -m tgsessionconv inspect "BQ...очень_длинная_строка..."
```

### Конвертировать в tdata

```bash
python -m tgsessionconv to-tdata my_account.session -o ./out
```

Создаст `./out/tdata/`. Скопируйте эту папку `tdata` в рабочий каталог Telegram
Desktop (заменив существующую) и запустите клиент — он войдёт под этим аккаунтом.

Расположение рабочего каталога tdesktop:

| ОС | Путь |
|----|------|
| Windows (установлен) | `%APPDATA%\Telegram Desktop\tdata` |
| Windows (portable)   | `<папка_программы>\tdata` |
| macOS | `~/Library/Application Support/Telegram Desktop/tdata` |
| Linux | `~/.local/share/TelegramDesktop/tdata` |

Можно защитить tdata локальным паролем (Local Passcode tdesktop):

```bash
python -m tgsessionconv to-tdata my_account.session -o ./out --passcode 1234
```

### Проверить готовую tdata

```bash
python -m tgsessionconv verify-tdata ./out/tdata
```

### Программный API

```python
from tgsessionconv import load_pyrogram
from tgsessionconv.tdata import write_tdata, read_tdata

session = load_pyrogram("my_account.session")   # путь к .session или строка
write_tdata(session, "out/", passcode=b"")      # out/tdata/
print(read_tdata("out/tdata").summary())        # обратное чтение
```

---

## Что и как устроено (результат анализа исходников)

### 1. Pyrogram / Kurigram

Источник: `pyrogram/storage/sqlite_storage.py`, `pyrogram/storage/storage.py`.

* **Файл `.session`** — это база **SQLite**. Главная таблица:

  ```sql
  CREATE TABLE sessions (
      dc_id INTEGER PRIMARY KEY, server_address TEXT, port INTEGER,
      api_id INTEGER, test_mode INTEGER, auth_key BLOB,
      date INTEGER NOT NULL, user_id INTEGER, is_bot INTEGER);
  ```

  Ровно одна строка. Ключевые поля: `dc_id`, `auth_key` (256‑байтный MTProto
  ключ), `user_id`, `test_mode`.

* **Строковая сессия** — `base64.urlsafe(struct ">BI?256sQ?")` =
  `(dc_id, api_id, test_mode, auth_key[256], user_id, is_bot)`. Поддержаны и два
  устаревших формата (`>B?256sI?`, `>B?256sQ?`).

Для конвертации значимы только `dc_id`, `auth_key`, `user_id` — это и есть
переносимая MTProto‑авторизация.

### 1b. Telethon

Источник: `telethon/sessions/sqlite.py`, `telethon/sessions/string.py`.

* **`.session` (SQLite)** — таблица `sessions(dc_id, server_address, port,
  auth_key, takeout_id)`. Важно: Telethon **не хранит `user_id`** (берёт его из
  API во время работы), поэтому при конвертации из Telethon `user_id` будет
  `None`, если не указать `--user-id`.
* **Строковая сессия** — `'1' + base64url(struct '>B{ip}sH256s')` =
  `(dc_id, упакованный_IP, port, auth_key)` (IPv4 → 4 байта, IPv6 → 16).

### 1c. mtcute

источник: `@mtcute/core` — `highlevel/utils/string-session.ts`, `utils/dcs.ts`,
`storage/sqlite/repository/*`, `highlevel/storage/service/current-user.ts`.

* **строковая сессия** (`exportSession()` / `importSession()`) — base64url без
  `=` от: `uint8 version=3`, `int32 flags` (1 = есть self, 2 = test (старое),
  4 = есть отдельный media‑dc), `bytes main_dc`, `[bytes media_dc]`,
  `[int53 user_id, Bool is_bot]`, `bytes auth_key`. числа little‑endian, `bytes` —
  tl‑сериализация (длина + выравнивание до 4). dc‑опция: `[2, dc_id, flags]` +
  `string ip` + `int32 port`, flags: 1 = ipv6, 2 = media only, 4 = test.
* **sqlite‑хранилище** (`SqliteStorage`, по умолчанию `client.session` в
  `@mtcute/node`) — `auth_keys(dc, key)`, `key_value(key, value)` с ключами
  `dc_main` (dc‑опция как выше) и `current_user` (`int32 1, int32 flags,
  int53 user_id, …`, flags 1 = бот), плюс `mtcute_migrations(repo, version)`.
  при записи создаются только эти таблицы, остальные (peers, message_refs)
  mtcute досоздаёт сам при первом запуске.

### 2. Telegram Desktop (`tdata`)

Источники: `storage/storage_account.cpp`, `storage/storage_domain.cpp`,
`storage/details/storage_file_utilities.cpp`, `mtproto/mtproto_auth_key.cpp`,
`main/main_account.cpp`.

Для одного аккаунта (имя данных по умолчанию `data`) создаются файлы:

```
tdata/
  key_datas              # доменный файл-ключ
  D877F783D5D3EF8Cs      # MTP-авторизация (здесь лежит auth_key)
  D877F783D5D3EF8C/
    maps                 # карта аккаунта (пустая, но корректная)
```

Имя `D877F783D5D3EF8C` = `ToFilePart(md5("data")[:8] как little-endian uint64)`.

**Контейнер `TDF$`** (каждый файл):

```
"TDF$"  +  int32_LE(version)  +  data  +  MD5(data + int32LE(len) + int32LE(version) + "TDF$")
```

`data` — это QByteArray'ы, сериализованные Qt `QDataStream` (big‑endian; QByteArray
= `uint32_BE длина` + байты, либо `0xFFFFFFFF` для null).

**Локальное шифрование** (`EncryptLocal`):

1. тело = `uint32_LE(size)` + полезные данные, дополненные случайными байтами до
   кратности 16 (только если не кратно);
2. `msgKey = SHA1(тело)[:16]`;
3. `aesKey, aesIV = prepareAES_oldmtp(localKey, msgKey, send=false)` — схема
   вывода ключей MTProto v1 (см. `mtproto_auth_key.cpp`);
4. результат = `msgKey` + `AES‑256‑IGE(тело)`.

**Ключи:**

* `localKey` — случайные 256 байт (используются как MTProto‑ключ при AES‑IGE).
* `passcodeKey = PBKDF2-HMAC-SHA512(SHA512(salt+passcode+salt), salt, iter, 256)`,
  где `iter = 1` без пароля и `100000` с паролем.
* `key_datas` хранит: `salt(32)`, `EncryptLocal(localKey, passcodeKey)`,
  `EncryptLocal(список_аккаунтов, localKey)`.

**MTP‑авторизация** (`serializeMtpAuthorization`, файл `D877F783D5D3EF8Cs`):

```
uint64 kWideIdsTag (0xFFFFFFFFFFFFFFFF)
uint64 user_id
int32  main_dc_id
int32  keys_count (=1)
  int32 dc_id ; 256 байт auth_key (raw)
int32  keys_to_destroy_count (=0)
```

всё это оборачивается как `int32(dbiMtpAuthorization=0x4b) + QByteArray(блоб)`,
шифруется `localKey` и кладётся в `TDF$`.

> Поле `version` по умолчанию `2008092`: tdesktop отказывается читать файл, чья
> версия *больше* версии клиента, поэтому заниженное значение максимизирует
> совместимость, оставаясь на «современной» (мультиаккаунтной) ветке формата.

### 3. Telegram-iOS

Анализ исходников (`MtProtoKit`, `TelegramCore`, `Postbox`, `BuildConfig`):

* **`MTFileBasedKeychain` больше не используется** — это пустая заглушка. Раньше
  ключ лежал в отдельном `.keychain`‑файле; теперь `MTContext` пишет всю карту
  «датацентр → authInfo» через абстрактный `MTKeychain`, реализация которого
  (`Network.swift`, класс `Keychain`) направляет данные **в зашифрованную
  базу аккаунта (Postbox)**.
* **Раскладка на диске** (`rootPath = <AppGroupContainer>/telegram-data`):

  ```
  <root>/account-<uint64 id>/postbox/db_sqlite     # SQLCipher-шифрованная база аккаунта
  <root>/accounts-metadata/db/db_sqlite            # ОТКРЫТЫЙ индекс аккаунтов
  <root>/.tempkey                                   # 48 байт = 32 ключ + 16 соль
  ```

* **Ключ шифрования базы — НЕ привязан к устройству.** `BuildConfig
  deviceSpecificEncryptionParameters` читает/создаёт **открытый файл `.tempkey`**
  (48 байт). Ветка с Secure Enclave / iOS‑keychain в коде **закомментирована**.
  Поэтому офлайн‑реконструкция в принципе возможна (нет секрета в системном
  keychain iOS).
* **Где auth_key:** внутри Postbox‑базы, в таблице `KeychainTable` строка с ключом
  **`"persistent:datacenterAuthInfoById"`**, значение —
  `NSKeyedArchiver({ NSNumber(dcId) : MTDatacenterAuthInfo })`. Плюс
  `AuthorizedAccountState(masterDatacenterId, peerId)`.
* **`MTDatacenterAuthInfo`** (NSCoding): `authKey`(NSData 256), `authKeyId`(int64),
  `validUntilTimestamp`(int32), `saltSet`(NSArray), `authKeyAttributes`(NSDictionary).
  `authKeyId` = последние 8 байт `SHA1(authKey)` как little‑endian int64.

**Полная сборка контейнера (команда `to-ios` / `--to ios`).** Раскладка полностью
повторяет реальное устройство (`root` становится `<AppGroupContainer>/telegram-data`):

```
root/
  .tempkey                                       48 байт (32 ключ + 16 соль)
  account-<uint64 recordId>/postbox/db/db_sqlite  Postbox (SQLite; на устройствах
      t0 (key INTEGER): строка 2 → PostboxEncoder(AuthorizedAccountState)      без шифрования)
      t1 (key BLOB): "persistent:datacenterAuthInfoById"
                     → NSKeyedArchiver({NSNumber(dc): MTDatacenterAuthInfo})
      __meta_fulltext_tables;  PRAGMA user_version = 4
  accounts-metadata/atomic-state                 открытый JSON: record с атрибутами
      environment + backupData (AccountBackupData — переносимый auth-ключ)
```

Главный, **устройство‑независимый** механизм — атрибут **`backupData`** в
`atomic-state`: это `AccountBackupData` (`masterDatacenterId`, `peerId`,
`masterDatacenterKey`, `masterDatacenterKeyId`), которым Telegram‑iOS сам
переносит аккаунт между установками. Плюс постбокс с `AuthorizedAccountState`
(`t0`) и auth‑ключом в keychain (`t1`). Постбокс по умолчанию **не шифруется**
(как на реальных устройствах, `forceEncryptionIfNoSet=false`), поэтому не зависит
от `.tempkey`; при желании `--encrypt-postbox` включает SQLCipher.

Детали формата, воспроизведённые точно:

* **SQLCipher v4** с raw‑ключом `PRAGMA key="x'<hex(key)><hex(salt)>'"` (48 байт) и
  `cipher_plaintext_header_size=32` — параметры берутся из файла `.tempkey`
  (он **не привязан к устройству**, Secure‑Enclave‑ветка в коде отключена).
  Формат страниц v4 (AES‑256‑CBC + HMAC‑SHA512 на страницу, `hmac_key =
  PBKDF2‑SHA512(enc_key, salt⊕0x3a, 2)`, номер страницы в HMAC — little‑endian)
  реализован на чистом Python; внутренняя SQLite‑БД строится stdlib `sqlite3`
  с 80 зарезервированными байтами на страницу.
* **PostboxEncoder** (формат `Coding.swift`): ключ = 1 байт длины + UTF‑8, далее
  1 байт `ValueType`, далее значение; объект = `typeHash` (MurmurHash3 x86_32,
  seed `-137723950`, от имени класса) + длина + поля. `AuthorizedAccountState`
  пишется как корневой объект под ключом `"_"`.
* **`atomic-state`** — JSON ровно по `Codable` (`accessChallengeData` опускается →
  трактуется как `.none`; `id` = десятичная строка, совпадает с именем каталога).

**Что проверено офлайн (а что нет).** Каждый слой проверен настолько, насколько
это возможно без устройства:

* SQLCipher‑база, созданная встроенным чистым Python‑кодом, **открывается и
  читается настоящим SQLCipher 4** (кросс‑проверка в тестах) — формат страниц v4
  стабилен между 4.x, как в приложении;
* блоб `NSKeyedArchiver` **декодируется настоящим Foundation** (через подставной
  класс `MTDatacenterAuthInfo`) — все поля совпадают;
* блоб `PostboxEncoder` совпадает **байт‑в‑байт** со спецификацией из исходников, а
  `murMurHashString32` сверён с эталонной C‑реализацией;
* `atomic-state` соответствует декодеру `Codable`.

**Проверено на реальной сессии.** На настоящей выгрузке `telegram-data` с
устройства: `read_ios` корректно достаёт ключ из `backupData`, декодированный
`user_id` совпадает с `peerId` устройства, а вычисленный `authKeyId` — с
`masterDatacenterKeyId`. Конвертация iOS → Pyrogram даёт рабочую сессию:
`get_me()` в живом Telegram возвращает верные `id`/`username`/`phone`. Полный
цикл **iOS → Pyrogram → iOS → Pyrogram → get_me** тоже проходит — ключ переносится
без потерь и раскладка совпадает с устройством (постбокс `postbox/db/db_sqlite`,
плейнтекст; `backupData` в `atomic-state`).

Единственное, что не тестировалось здесь, — **сам импорт в приложение на
устройстве** (нужен iPhone). Но так как раскладка и `backupData` побайтово
повторяют структуру заведомо рабочей сессии с устройства, уверенность высокая.

---

## Структура проекта

```
tgsessionconv/
  model.py            TelegramSession — нейтральное представление сессии
  formats.py          реестр форматов: автоопределение + конвертация любой→любой
  aes_ige.py          AES-256 + режим IGE (cryptography → быстрый путь, иначе чистый Python)
  crypto.py           prepareAES_oldmtp, EncryptLocal/DecryptLocal, CreateLocalKey, key_id
  qt.py               QDataStream-совместимые reader/writer
  tdf.py              контейнер TDF$ (+ проверка MD5-подписи)
  pyrogram_session.py Pyrogram/Kurigram: чтение и запись (SQLite + строка)
  telethon_session.py Telethon: чтение и запись (SQLite + строка)
  mtcute_session.py   mtcute: чтение и запись (SQLite + строка)
  tdata.py            Telegram Desktop: запись и чтение папки tdata
  nskeyedarchiver.py  NSKeyedArchiver (для iOS), сверен с Foundation
  postbox.py          PostboxEncoder + murMurHashString32 (сверен с C-эталоном)
  sqlcipher_lite.py   чистый Python SQLCipher v4 (сверен с настоящим движком)
  sqlcipher_db.py     слой SQLCipher: по умолчанию lite, опц. биндинг/CLI
  telegram_ios.py     iOS: блоб auth-info + частичный экспорт
  ios_postbox.py      iOS: полная сборка контейнера (postbox + accounts-metadata)
  cli.py / __main__.py консольный интерфейс
tests/
  test_convert.py     модульные и end-to-end тесты (iOS — при наличии SQLCipher)
```

---

## Тесты

```bash
python tests/test_convert.py        # без зависимостей
# или
pytest -q
```

Проверяется: AES‑256 (вектор NIST), round‑trip IGE, round‑trip EncryptLocal,
чтение Pyrogram (SQLite и строка), полная конвертация в tdata и обратное чтение,
отклонение неверного пароля, корректность имён файлов (`D877F783D5D3EF8C`).

---

## Замечания и ограничения

* Конвертируется именно **авторизация** (auth_key + DC + user_id). Контакты,
  черновики, кэш сообщений не переносятся — они подтянутся с серверов Telegram.
* Один auth_key — это одна активная сессия. Параллельный вход тем же ключом из
  двух клиентов Telegram, как правило, приводит к рассинхронизации; используйте
  ключ в одном месте.
* Используйте только со своими аккаунтами и аккаунтами, на доступ к которым у вас
  есть разрешение.

## Лицензия

MIT. Содержит факты формата, восстановленные из открытых исходников Telegram
Desktop и Pyrogram/Kurigram; чужой код не копировался дословно.
