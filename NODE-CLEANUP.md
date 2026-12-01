# Безопасное удаление ноды Remnawave / HY2

Запускать **на VPS панели**, не на ноде. Требуется Python 3.8+ и systemd. Сначала сделайте резервную копию панели штатными средствами и прекратите параллельные изменения панели/ручные запуски синхронизации.

```bash
curl -fL https://raw.githubusercontent.com/LendryHD/remnawave-xhttp-hy2/feature/safe-node-cleanup/rw-node-cleanup.py -o /tmp/rw-node-cleanup.py
less /tmp/rw-node-cleanup.py
sudo python3 /tmp/rw-node-cleanup.py
```

1. **Удалить ноду Remnawave**: домен, UUID, предварительный план, подтверждение DELETE UUID. Хосты удаляются только при однозначной связи; общие/неоднозначные блокируют операцию. Выделенный профиль удаляется только после отдельного подтверждения PROFILE UUID и повторной проверки связей. Затем предлагается очистка HY2.
2. **Очистить данные о Hysteria2**: проверяются все профили на ссылки на сертификат. Если ссылки остались, сначала уберите их в панели. После CLEAN DOMAIN останавливаются таймер и служба, блокируется синхронизация, удаляются локальные копии и резервная пара, конфигурация, выделенный файл токена (если не используется другими конфигурациями), pending и файлы юнитов. Общий токен eGames не удаляется. Пустой lock-файл сохраняется.
0. Выход.

API локальный, без прокси и редиректов, с заголовками eGames. Неизвестная схема ответа или ошибка останавливает работу. Операции API не транзакционные: после частичного сбоя проверьте панель и повторно выполните нужный пункт. Скрипт не удаляет исходные Caddy-сертификаты, SSH-ключи, записи NetBird/DNS, базы данных, журналы, биллинг и удалённый VPS. Не запускает рестарты других нод. Не гарантирует очистку исторических данных.

Источники:
- https://docs.rw/api/
- https://wiki.egam.es/ru/installation/panel-and-node/
- https://github.com/eGamesAPI/remnawave-reverse-proxy/blob/main/src/api/remnawave_api.sh
- https://github.com/eGamesAPI/remnawave-reverse-proxy/blob/main/src/modules/add_node.sh
- https://github.com/remnawave/backend/tree/main/libs/contract
- rw-hy2-cert-sync.sh из данного репозитория.

Проверки без доступа к панели:
```bash
python3 -m py_compile rw-node-cleanup.py
python3 -m unittest discover -s tests -p test_node_cleanup.py
```

До проверки на тестовой панели считать экспериментальным. Не запускать на рабочей панели без резервной копии и проверки списка удаляемых ресурсов.
