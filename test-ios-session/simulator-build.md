# Тест в iOS Simulator — проверенный рецепт ✅

**Проверено:** собрал Telegram‑iOS 12.9 под симулятор, подложил конвертированные
сессии — обе залогинились. Список чатов грузится, всё синкается.

## Почему device‑.ipa не подойёт

`.ipa` собран под устройство (`LC_BUILD_VERSION platform 2 = iOS device`).
Симулятору нужен бинарь под `platform 7` (iphonesimulator). Поэтому нужна
сборка из исходников под симулятор (`debug_sim_arm64`).

## 1. Исходники (с сабмодулями)

```bash
git clone --recursive -j8 https://github.com/TelegramMessenger/Telegram-iOS.git
cd Telegram-iOS
```

## 2. Конфиг

`api_id`/`api_hash` c https://my.telegram.org/apps. См.
[build-config.example.json](build-config.example.json) (для симулятора `team_id`
не важен, можно `0000000000`; `bundle_id` — `org.<openssl rand -hex 6>.Telegram`).

## 3. Два обязательных фикса (иначе сборка падает)

**a) Metal Toolchain** (Xcode 26 вынес его в отдельный компонент; Telegram
компилирует Metal‑шейдеры):

```bash
xcodebuild -downloadComponent MetalToolchain
```

**b) Патч сборочного скрипта** — команда `build` требует provisioning‑профили
даже для симулятора. Флаг отключения есть только у `generateProject`; включим его
и для `build`. В `build-system/Make/Make.py`, в функции `def build(...)`, сразу
после строки `bazel_command_line.set_configuration(arguments.configuration)`
добавь:

```python
    if 'sim' in arguments.configuration:
        bazel_command_line.set_disable_provisioning_profiles()
```

(это добавляет bazel‑флаг `--//Telegram:disableProvisioningProfiles`, который
`generateProject --disableProvisioningProfiles` использует штатно.)

## 4. Сборка под симулятор

```bash
python3 build-system/Make/Make.py \
    --overrideXcodeVersion \
    --cacheDir="$HOME/telegram-bazel-cache" \
    build \
    --configurationPath=/путь/к/config.json \
    --buildNumber=10000 \
    --configuration=debug_sim_arm64 \
    --xcodeManagedCodesigning
```

- `--overrideXcodeVersion` — репозиторий пинит Xcode 26.2, а у тебя другой (26.6);
  этот флаг снимает проверку.
- Bazel 8.4.2 скачается сам. Сборка ~17 минут (первый раз дольше, качает ~ГБ).
- Результат: `bazel-bin/Telegram/Telegram.ipa` — это zip с **simulator** `.app`.

Достать `.app`:

```bash
mkdir sim-app && unzip -q bazel-bin/Telegram/Telegram.ipa -d sim-app
# -> sim-app/Payload/Telegram.app   (проверь: otool -l .../Telegram | grep -A3 LC_BUILD_VERSION → platform 7)
```

## 5. Поставить в симулятор + подложить сессию

Скрипт [install-to-simulator.sh](install-to-simulator.sh) делает всё
(чистая переустановка, поиск app‑group контейнера через `simctl … groups`,
замена `telegram-data`, перезапуск):

```bash
cd test-ios-session
./install-to-simulator.sh /путь/sim-app/Payload/Telegram.app ./telegram-data-<id>
# скриншот:
xcrun simctl io booted screenshot out.png
```

Готово — Telegram в симуляторе откроется залогиненным под конвертированным аккаунтом.

## Альтернатива — реальное устройство

Device‑`.ipa` ставится на реальный iPhone (AltStore/Sideloadly), но доступ к
app‑group контейнеру у не‑джейлбрейк устройства закрыт (нужен Filza). Симулятор проще.
