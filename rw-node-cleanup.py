#!/usr/bin/env python3
"""Безопасное удаление нод и копий HY2. Запускать на панели eGames от root."""
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import urllib.request
import urllib.error
import uuid

CFG = Path("/etc/remnawave-hy2-sync")
STATE = Path("/var/lib/remnawave-hy2-sync")
CERT = Path("/opt/remnawave/xray-ssl")
BACKUP = Path("/var/backups/remnawave-hy2")
UNITS = Path("/etc/systemd/system")
TOKEN = Path("/usr/local/remnawave_reverse/token")
BASE = "http://127.0.0.1:3000/api"
CONTAINER_CERT = "/var/lib/remnawave/configs/xray/ssl"

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def domain_name(value):
    require(len(value) <= 253 and "." in value and all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x)
        for x in value.split(".")), "Некорректный домен (нижний регистр)")
    return value

def uid(value):
    require(isinstance(value, str) and str(uuid.UUID(value)) == value,
            "Некорректный UUID")
    return value

def safe_path(path):
    for p in (path, *path.parents):
        require(not p.is_symlink(), f"Символьная ссылка: {p}")
    return path

def regular(path):
    safe_path(path)
    if path.exists():
        require(path.is_file() and path.stat().st_uid == 0,
                f"Необычный файл: {path}")
    return path

def config(domain):
    path = regular(CFG / (domain + ".conf"))
    if not path.exists():
        return {}
    require(path.stat().st_mode & 0o777 == 0o600, "Небезопасные права настроек")
    data = {}
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("=")
        require(sep and re.fullmatch(r"[A-Z_]+", key), "Неизвестный формат настроек")
        parts = shlex.split(value)
        require(len(parts) == 1, "Неизвестный формат значения")
        data[key] = parts[0]
    require(data.get("DOMAIN") == domain, "Домен в настройках не совпадает")
    uid(data["NODE_UUID"])
    return data

class API:
    def __init__(self, path):
        path = regular(path)
        require(path.is_file() and path.stat().st_mode & 0o077 == 0,
                "Токен отсутствует или доступен другим пользователям")
        token = path.read_text().strip()
        require(token and not any(c.isspace() for c in token), "Некорректный токен")
        self.headers = {"Authorization": "Bearer " + token,
                        "X-Forwarded-For": "127.0.0.1",
                        "X-Forwarded-Proto": "https",
                        "X-Remnawave-Client-Type": "browser"}
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def call(self, path, method="GET"):
        req = urllib.request.Request(BASE + path, headers=self.headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as resp:
                if method == "DELETE":
                    require(resp.status == 204 or resp.status == 200,
                            "Неожиданный статус удаления")
                    if resp.status == 204:
                        return
                    body = json.load(resp)
                    require(body.get("response", {}).get("success") is True
                            if isinstance(body.get("response"), dict) else False,
                            "API не подтвердил удаление")
                    return
                return json.load(resp)["response"]
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path}: HTTP {e.code}") from None

    def snapshot(self):
        nodes = self.call("/nodes")
        hosts = self.call("/hosts")
        profiles_response = self.call("/config-profiles")
        profiles = profiles_response["configProfiles"]
        require(isinstance(nodes, list) and isinstance(hosts, list)
                and isinstance(profiles, list) and profiles_response["total"] == len(profiles),
                "Неизвестный или неполный ответ API")
        for n in nodes:
            uid(n["uuid"])
            require(isinstance(n["address"], str), "Неизвестная схема ноды")
            p = n["configProfile"]["activeConfigProfileUuid"]
            if p is not None:
                uid(p)
        for h in hosts:
            uid(h["uuid"])
            require(isinstance(h["nodes"], list) and isinstance(h["address"], str),
                    "Неизвестная схема хоста")
            for n in h["nodes"]:
                uid(n)
            p = h["inbound"]["configProfileUuid"]
            if p is not None:
                uid(p)
        for p in profiles:
            uid(p["uuid"])
            require(isinstance(p["nodes"], list) and isinstance(p["config"], dict),
                    "Неизвестная схема профиля")
        return nodes, hosts, profiles

def confirm(prompt, phrase):
    print(prompt)
    return input(f"Для подтверждения введите {phrase}: ").strip() == phrase

def references(profiles, domain):
    # Проверяем весь JSON, в том числе неактивные инбаунды.
    paths = [str(CERT / domain), CONTAINER_CERT + "/" + domain]
    return [p["uuid"] for p in profiles
            if any(path in json.dumps(p["config"], ensure_ascii=False) for path in paths)]

def unit_name(domain):
    return "rw-hy2-" + domain.replace(".", "-")

def systemctl(*args, capture=False):
    return subprocess.run(["systemctl", *args], check=True, text=True,
                          capture_output=capture)

def cleanup_plan(domain):
    unit = unit_name(domain)
    for p in safe_path(CFG).glob("*.conf"):
        if p.stem != domain:
            require(unit_name(p.stem) != unit, "Коллизия имени systemd")
    service = regular(UNITS / (unit + ".service"))
    timer = regular(UNITS / (unit + ".timer"))
    # Проверяем точное происхождение юнитов; неизвестные drop-in не удаляем.
    for p, marker in [(service, "ExecStart=/bin/bash /usr/local/sbin/rw-hy2-cert-sync.sh run " + domain),
                      (timer, "Description=HY2 certificate check (" + domain + ")")]:
        require(not (UNITS / (p.name + ".d")).exists(), "Обнаружен drop-in systemd")
        result = systemctl("show", p.name, "-p", "FragmentPath", "-p", "DropInPaths", capture=True)
        props = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        require(not props.get("DropInPaths"), "Обнаружен drop-in systemd")
        require(props.get("FragmentPath", "") in ("", str(p)), "Неизвестный путь юнита")
        if p.exists():
            require(marker in p.read_text().splitlines(), f"Чужой юнит: {p}")
    files = [service, timer, CFG / (domain + ".conf"), CFG / (domain + ".token"),
             STATE / (domain + ".pending")]
    # Не удаляем токен, если он указан у другой ноды.
    local_token = CFG / (domain + ".token")
    for p in CFG.glob("*.conf"):
        if p.stem != domain:
            require(config(p.stem).get("PANEL_TOKEN") != str(local_token),
                    "Токен используется другой нодой")
    dirs = [CERT / domain, BACKUP / domain]
    for d in dirs:
        safe_path(d)
        if d.exists():
            require(d.is_dir() and d.stat().st_uid == 0, f"Необычный каталог: {d}")
            for p in d.iterdir():
                require(p.name in {"fullchain.pem", "privkey.key",
                                   "fullchain.pem.new", "privkey.key.new"},
                        f"Неизвестный файл: {p}")
                files.append(p)
    for p in files:
        regular(p)
    return service, timer, files, dirs

def cleanup(api, domain):
    require(not references(api.snapshot()[2], domain),
            "Сертификат ещё указан в профиле. Удалите/измените инбаунд перед очисткой.")
    service, timer, files, dirs = cleanup_plan(domain)
    print("Файлы для удаления:")
    for p in files:
        if p.exists():
            print(" ", p)
    if not confirm("Caddy на ноде не затрагивается.", "CLEAN " + domain):
        return
    if timer.exists():
        systemctl("disable", "--now", timer.name)
    if service.exists():
        systemctl("stop", service.name)
    safe_path(STATE).mkdir(mode=0o700, exist_ok=True)
    lock = regular(STATE / (domain + ".lock"))
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(not references(api.snapshot()[2], domain), "Профили изменились")
        cleanup_plan(domain)
        for p in files:
            regular(p).unlink(missing_ok=True)
        for d in dirs:
            if d.exists():
                d.rmdir()
        systemctl("daemon-reload")
    print("Копии HY2, резервная пара, настройки и таймер удалены.")
    print("Пустой lock-файл намеренно оставлен для совместимости блокировки.")

def node_plan(api, node_id, domain):
    nodes, hosts, profiles = api.snapshot()
    node = next((n for n in nodes if n["uuid"] == node_id), None)
    require(node is not None, "Нода не найдена")
    profile_id = node["configProfile"]["activeConfigProfileUuid"]
    profile = next((p for p in profiles if p["uuid"] == profile_id), None)
    exclusive = bool(profile and {n["uuid"] for n in profile["nodes"]} == {node_id}
                     and not any(n["uuid"] != node_id and
                                 n["configProfile"]["activeConfigProfileUuid"] == profile_id
                                 for n in nodes))
    delete_hosts, ambiguous = [], []
    for h in hosts:
        linked = h["nodes"]
        same_address = h["address"].lower() in {node["address"].lower(), domain}
        shared_address = any(n["uuid"] != node_id and n["address"].lower() == h["address"].lower() for n in nodes)
        same_profile = profile_id is not None and h["inbound"]["configProfileUuid"] == profile_id
        if linked == [node_id] and same_address and not shared_address:
            delete_hosts.append(h)
        elif not linked and same_address and same_profile and exclusive and not shared_address:
            delete_hosts.append(h)
        elif node_id in linked or same_address or (same_profile and exclusive):
            ambiguous.append(h)
    # Не допускаем удаления ноды, если это может изменить смысл общих хостов.
    return node, profile if exclusive else None, delete_hosts, ambiguous

def delete_node(api, domain, cfg):
    nodes, _, _ = api.snapshot()
    for n in nodes:
        print(n["uuid"], n["name"], n["address"])
    node_id = uid(input("UUID ноды: ").strip())
    require(not cfg or cfg["NODE_UUID"] == node_id, "UUID не совпадает с HY2 настройками")
    node, profile, hosts, ambiguous = node_plan(api, node_id, domain)
    require(cfg or node["address"].lower() == domain, "Домен не совпадает с адресом ноды")
    cleanup_plan(domain)
    print("Нода:", node["name"], node["address"], node_id)
    for h in hosts:
        print("Удаляемый хост:", h["uuid"], h["remark"], h["address"])
    if ambiguous:
        for h in ambiguous:
            print("Неоднозначный/общий хост:", h["uuid"], h["remark"], h["address"])
        raise RuntimeError("Разберите общие хосты в панели. Ничего не удалено.")
    print("Выделенный профиль:", profile["name"] if profile else "нет (сохраняем)")
    if not confirm("Будут удалены перечисленные хосты и нода.", "DELETE " + node_id):
        return
    remove_profile = bool(profile and confirm("Удаление профиля может убрать его инбаунды из сквадов.",
                                              "PROFILE " + profile["uuid"]))
    # Повторно проверяем план перед первым изменением.
    require(stable_plan(node_plan(api, node_id, domain)) == stable_plan((node, profile, hosts, ambiguous)),
            "План изменился; начните заново")
    for h in hosts:
        current = node_plan(api, node_id, domain)
        require(not current[3] and h in current[2], "Связи хоста изменились")
        api.call("/hosts/" + uid(h["uuid"]), "DELETE")
        print("Хост удалён:", h["uuid"])
    current = node_plan(api, node_id, domain)
    require(not current[2] and not current[3], "Появились связанные хосты")
    api.call("/nodes/" + node_id, "DELETE")
    print("Нода удалена:", node_id)
    if remove_profile:
        remaining_nodes, remaining_hosts, remaining_profiles = api.snapshot()
        pid = profile["uuid"]
        p = next((p for p in remaining_profiles if p["uuid"] == pid), None)
        require(p is not None and not p["nodes"] and p["config"] == profile["config"]
                and not any(h["inbound"]["configProfileUuid"] == pid for h in remaining_hosts)
                and not any(n["configProfile"]["activeConfigProfileUuid"] == pid for n in remaining_nodes),
                "Профиль изменился или используется; профиль сохранён")
        api.call("/config-profiles/" + uid(pid), "DELETE")
        print("Профиль удалён:", pid)
    if references(api.snapshot()[2], domain):
        print("HY2 сохранена: сертификат ещё указан в профиле. После исправления используйте пункт 2.")
    else:
        cleanup(api, domain)

def stable_plan(plan):
    n, p, h, a = plan
    return (n["uuid"], n["address"], n["configProfile"], p, h, a)

def main():
    require(os.geteuid() == 0, "Запускайте от root на панели")
    print("1) Удалить ноду Remnawave")
    print("2) Очистить данные о Hysteria2")
    print("0) Выход")
    choice = input("Выбор: ").strip()
    if choice == "0":
        return
    require(choice in ("1", "2"), "Неизвестный пункт")
    domain = domain_name(input("Домен ноды: ").strip())
    cfg = config(domain)
    api = API(Path(cfg.get("PANEL_TOKEN", str(TOKEN))))
    if choice == "1":
        delete_node(api, domain, cfg)
    else:
        cleanup(api, domain)

if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, KeyError, TypeError, OSError,
            subprocess.CalledProcessError, EOFError, KeyboardInterrupt) as e:
        print("Остановлено:", e, file=sys.stderr)
        print("Если операция прервалась после удаления, проверьте состояние в панели.", file=sys.stderr)
        sys.exit(1)
