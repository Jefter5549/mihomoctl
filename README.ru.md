# mihomoctl

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

Компактный установщик и нативный runtime CLI для Mihomo на Linux.

[English version](README.md)

## Что это?

mihomoctl устанавливает и обслуживает [Mihomo](https://wiki.metacubex.one/) (Clash-meta) на Linux с systemd. Он ставит ядро, сервис и таймер обновления, а затем показывает нативный граф policy-групп Mihomo, не подменяя его собственной моделью маршрутизации.

Работает с любой Mihomo-совместимой подпиской (Remnawave, RoscomVPN или ваш провайдер).

```bash
curl -fsSL https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh | sudo bash
```

## Быстрый старт

**Установка или обновление (всё одной командой):**

```bash
curl -fsSL "https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh?v=$(date +%s)" | sudo bash
```

Установщик определяет пакетный менеджер, ставит Python + PyYAML, скачивает последний бинарник mihomo, копирует все файлы и спрашивает, скачать ли шаблон маршрутизации RoscomVPN.

**Установите подписку и запуститесь:**

```bash
sudo mihomoctl sub set <ваша-ссылка-на-подписку>
sudo mihomoctl sub update
sudo mihomoctl enable
```

**Удалить всё:**

```bash
curl -fsSL "https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh?v=$(date +%s)" | sudo bash -s -- --remove
```

## Содержание

- [Возможности](#возможности)
- [Требования](#требования)
- [Установка](#установка)
- [Шаблон маршрутизации](#шаблон-маршрутизации)
- [Команды](#команды)
- [Конфигурация](#конфигурация)
- [Systemd-юниты](#systemd-юниты)
- [Структура файлов](#структура-файлов-после-установки)
- [Обновление](#обновление)
- [Разработка](#разработка)
- [Удаление](#удаление)
- [Решение проблем](#решение-проблем)
- [См. также](#см-также)
- [Лицензия](#лицензия)

## Возможности

- **Однокомандная установка** — определяет apt/dnf/pacman, ставит всё
- **Управление подпиской** — установка URL, автообновление по таймеру, настройка цикла
- **Нативное управление группами** — Selector и автоматические группы отображаются ровно так, как их отдаёт Mihomo
- **Graph-aware выбор маршрута** — вложенные Selector настраиваются от внутреннего ребра к внешнему
- **Проверка задержки** — активная либо все конечные прокси под одной или несколькими группами
- **Override перехвата трафика** — переключает только `tun.enable` между TUN, proxy-портами и значением подписки
- **Безопасные fake-IP маршруты** — активный fake-IP pool не остаётся внутри исключений TUN-маршрута подписки
- **Управление сервисом** — включение/выключение/перезапуск mihomo из CLI
- **Выбор хранит ядро** — источником истины для каждого ребра группы остаётся Mihomo
- **Конфигом владеет подписка** — DNS, порты, правила, группы и нативный routing mode не переписываются
- **Безопасные обновления** — скачанный конфиг проверяется до атомарной замены
- **Проверка ядра** — SHA-256 релиза проверяется до установки Mihomo

## Требования

- Linux с systemd
- Python 3
- PyYAML (`python3-yaml`)
- fzf (опционально, для интерактивных пикеров)

## Установка

### Полная установка (рекомендуется)

```bash
git clone https://github.com/MrJefter/mihomoctl.git
cd mihomoctl
sudo make install
sudo ./install.sh
```

Установщик:
1. Определит пакетный менеджер и поставит `python3` + `python3-yaml`
2. Скачает последний бинарник mihomo
3. Скопирует mihomoctl, systemd-юниты и вспомогательные скрипты
4. Спросит, скачать ли шаблон маршрутизации RoscomVPN

### Ручная установка

Если предпочитаете ставить зависимости вручную:

```bash
sudo make install    # только копирует файлы
sudo mihomoctl sub set
sudo mihomoctl sub update
sudo mihomoctl enable
```

## Шаблон маршрутизации

При установке будет вопрос:

```
Download RoscomVPN routing template? [Y/n]
```

Это скачает готовый конфиг из [hydraponique/roscomvpn-routing](https://github.com/hydraponique/roscomvpn-routing) с:

- Преднастроенными группами прокси (VPN, YouTube, Discord, Игры и т.д.)
- 40+ рулсетами для маршрутизации РФ/РБ
- Провайдерами правил для блокировки рекламы, шпионского ПО Windows, торрентов
- Прямым доступом для RU/BY-сервисов

Если откажетесь, нужно будет вставить свою ссылку на подписку:

```bash
sudo mihomoctl sub set <ваша-ссылка>
sudo mihomoctl sub update
```

## Команды

### Маршруты, группы и прокси

```bash
mihomoctl route status                 # активные пути от корней маршрутизации
mihomoctl route pick [root]            # интерактивный обход вложенных Selector
mihomoctl group list [--all]           # список групп; --all включает hidden
mihomoctl group show <group>            # непосредственные элементы и текущее ребро
mihomoctl group select <group> <member> # изменить ровно одно ребро Selector
mihomoctl group pin <group> <member>    # закрепить URLTest/Fallback на элементе
mihomoctl group unpin <group>           # вернуть URLTest/Fallback в автоматический режим
mihomoctl proxy test <target> [...]     # проверить активный конечный прокси целей
mihomoctl proxy test --all <group>      # проверить все конечные прокси под группой
mihomoctl proxy list                    # список импортированных прокси
sudo mihomoctl proxy import <uri>       # импорт VLESS ссылки (REALITY/TLS)
sudo mihomoctl proxy remove <name>      # удалить импортированный прокси
```

`route pick` предназначен для вложенных подписок. Например, выбор
`VPN → Manual → node` сначала применяет `Manual → node`, а затем
`VPN → Manual`. Команда `group select` меняет ровно одно непосредственное
ребро Selector. Автоматические группы управляются отдельно через `pin`/`unpin`.

### Перехват трафика хоста

```bash
sudo mihomoctl mode            # показать режим, даже если ядро выключено
sudo mihomoctl mode tun        # переопределить только tun.enable=true
sudo mihomoctl mode proxy      # переопределить только tun.enable=false; использовать proxy-порты
sudo mihomoctl mode inherit    # удалить override и наследовать tun.enable из подписки
```

Эта команда — alias режима перехвата трафика хоста, а не нативный routing
`mode` Mihomo. Она не меняет `mode: rule|global|direct`, DNS, порты,
policy-группы или правила. Если ядро активно, новое значение `tun.enable`
применяется live-запросом `PATCH` к контроллеру; если ядро выключено,
mihomoctl валидирует и записывает конфиг, не запуская сервис.

### Управление подпиской

```bash
sudo mihomoctl sub list             # список подписок (* отмечает активную)
sudo mihomoctl sub add <name> [url] # добавить подписку (флаг --use для активации)
sudo mihomoctl sub use <name>       # переключить активную подписку и обновить
sudo mihomoctl sub remove <name>    # удалить подписку
sudo mihomoctl sub set [url]        # установить URL (промпт если без аргумента)
sudo mihomoctl sub update [name]    # скачать, проверить, атомарно установить и перезагрузить
sudo mihomoctl sub cycle            # изменить интервал автообновления
```

### Overlay-правила

```bash
mihomoctl rules list                       # список активных overlay-правил
sudo mihomoctl rules add <rule...>         # добавить overlay-правила (напр. 'DOMAIN-SUFFIX,example.com,DIRECT')
sudo mihomoctl rules clear                 # очистить overlay-правила
```

### Управление сервисом

```bash
sudo mihomoctl enable      # systemctl enable --now mihomo.service
sudo mihomoctl disable     # systemctl disable --now mihomo.service
sudo mihomoctl restart     # пересобрать конфиг и перезапустить mihomo.service
mihomoctl status           # сервис, подписка, маршрутизация, сеть
mihomoctl logs             # tail -f journalctl -u mihomo.service
```

## Конфигурация

### Как это работает

mihomoctl использует двухфайловую схему:

```
base.yaml + опциональный capture-mode override → (generate_config) → config.yaml
```

- **`base.yaml`** — шаблон подписки или конфиг RoscomVPN. Скачивается через `sub update` или при установке. **Не редактировать напрямую.**
- **`config.yaml`** — проверенный runtime-конфиг. Он сохраняет семантику подписки, кроме адреса локального контроллера и секрета, `tun.enable` при явном override и точного вычитания CIDR, необходимого при пересечении активного fake-IP pool с исключением TUN-маршрута. Также **не редактировать напрямую.**

Процесс:
1. `sub update` сохраняет подписку и итоговый конфиг во временные файлы
2. Mihomo проверяет временный `config.yaml`
3. Только валидная пара атомарно заменяет `base.yaml` и `config.yaml`
4. Работающий Mihomo перезагружает валидный конфиг через controller API; иначе он прочитает его при следующем старте

Опциональный capture-mode override меняет только `tun.enable`. Значение
`inherit` удаляет его и восстанавливает значение подписки. Этот слой намеренно
отделён от нативного `mode: rule|global|direct` Mihomo и не владеет DNS,
портами, правилами или группами.

При одновременно включённых TUN auto-route и fake-IP DNS mihomoctl также
проверяет их нативный межполевой инвариант: fake-IP pool нельзя исключать из
маршрутов TUN. Только пересекающаяся часть вычитается в сгенерированном
`config.yaml`; скачанный `base.yaml` и все непересекающиеся части исключения
подписки остаются без изменений.

Выбор групп не хранится в state-файле mihomoctl и не записывается обратно в
YAML подписки. Им владеет работающее ядро через нативный runtime API, а
сохранение между перезапусками определяется нативной настройкой подписки
`profile.store-selected`. Поэтому для команд `status`, `route` и `group`
Mihomo должен быть запущен.

### Своя подписка

Если у вас есть подписка Mihomo/Clash (от любого провайдера):

```bash
sudo mihomoctl sub set https://ваша-ссылка-на-подписку
sudo mihomoctl sub update
sudo mihomoctl enable
```

### Без RoscomVPN

Откажитесь от шаблона RoscomVPN при установке, затем вставьте свою подписку. Инструмент работает с любой Mihomo-совместимой подпиской.

## Systemd-юниты

| Юнит | Назначение |
|---|---|
| `mihomo.service` | Демон Mihomo |
| `mihomo-update.service` | Разовое обновление подписки (по таймеру) |
| `mihomo-update.timer` | Периодическое обновление (каждые 6 часов) |

Включение после установки:

```bash
sudo mihomoctl enable
sudo systemctl enable --now mihomo-update.timer  # опционально, автообновление подписки
```

## Структура файлов после установки

```
/usr/local/bin/mihomoctl              # основной CLI
/usr/local/bin/mihomoctl.py           # импортируемая реализация CLI
/usr/local/bin/mihomo                 # бинарник mihomo (скачивается install.sh)
/usr/local/bin/.mihomo.previous       # резерв предыдущей версии ядра
/usr/local/sbin/mihomo-update-config  # обёртка для sub update
/etc/mihomo/base.yaml                 # шаблон подписки (не редактировать)
/etc/mihomo/config.yaml               # генерируемый конфиг (не редактировать)
/etc/mihomo/capture-mode              # опциональный tun/proxy override перехвата
/etc/systemd/system/mihomo.service
/etc/systemd/system/mihomo-update.service
/etc/systemd/system/mihomo-update.timer
/var/lib/mihomoctl/controller.secret  # локальный ключ API (не выводится)
/var/lib/mihomoctl/state.json.legacy  # возможный архив при миграции с v1
```

## Обновление

```bash
curl -fsSL "https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh?v=$(date +%s)" | sudo bash
```

Или вручную:

```bash
cd ~/.local/share/mihomoctl
git pull
sudo make install
sudo mihomoctl restart
```

Тянет последний код и переустанавливает файлы. Конфиг подписки сохраняется; персистентность выбора определяется настройкой Mihomo `profile.store-selected`.

## Разработка

Все офлайн unit- и integration-тесты:

```bash
make check
```

Сетевые проверки включаются явно: `MIHOMOCTL_LIVE_TESTS=1 make test`.

## Удаление

```bash
curl -fsSL https://raw.githubusercontent.com/MrJefter/mihomoctl/master/install.sh | sudo bash -s -- --remove
```

Или вручную:

```bash
sudo make uninstall
sudo rm -rf /etc/mihomo /var/lib/mihomoctl ~/.local/share/mihomoctl
```

## Решение проблем

### Mihomo не запускается

Проверьте бинарник и валидность конфига:

```bash
/usr/local/bin/mihomo -t -d /etc/mihomo    # тест конфига
sudo mihomoctl logs                          # проверить логи
```

### API не отвечает

Для большинства команд Mihomo должен быть запущен. Проверьте:

```bash
sudo mihomoctl status
systemctl status mihomo.service
```

Если API показывает "down", перезапустите mihomo:

```bash
sudo mihomoctl restart
```

### fzf не найден

Установите fzf для интерактивных пикеров:

```bash
# Debian/Ubuntu
sudo apt install fzf

# Fedora
sudo dnf install fzf

# Arch
sudo pacman -S fzf
```

Без fzf команды используют нумерованные списки.

### Permission denied

Большинство команд требуют root. Используйте `sudo`:

```bash
sudo mihomoctl enable
sudo mihomoctl sub update
```

## См. также

[vika2603/mihomoctl](https://github.com/vika2603/mihomoctl) — Go-based CLI для продвинутого управления через API: мониторинг соединений в реальном времени, отладка DNS, проверка здоровья proxy-providers, инспекция правил и JSON-вывод для скриптов. Используйте оба: этот проект для настройки, vika2603 для отладки.

## Лицензия

[GPL-3.0](LICENSE)
