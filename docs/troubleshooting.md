# TechCore Troubleshooting Log

Файл фиксирует реальные сбои, их диагностику и правило, извлечённое из случая.
Стиль: симптом → причина → лечение → урок. Каждый случай связан с ADR.

---

## 2026-11-11: rpm говорит apache2 not installed, но httpd2.service существует

Симптом: `package apache2 is not installed`, при этом list-unit-files показывает
httpd.service, httpd2.service, ahttpd.socket.
Причина: в ALT Apache разрезан на суб-пакеты apache2-base, apache2-mods,
apache2-httpd-worker; монолитного пакета apache2 нет. ahttpd и vhttpd — не Apache,
grep ловит их по подстроке httpd (имена-обманки).
Диагностика: `rpm -qa | grep -iE 'httpd|apache'`; `rpm -ql apache2-base | grep
'^/etc'`; `rpm -ql apache2-httpd-worker | grep -E '/sbin/|systemd|^/var/log'`;
`systemctl show httpd2.service -p FragmentPath -p ExecStart -p Environment`.
Урок: см. ADR-0005 — имена пакетов/служб/бинарников брать из rpm и systemctl,
а не из RHEL/Debian-туториалов; дизамбигуацию делать через rpm -qf владельца.

---

## Профилактическое правило: мина stateful-фаервола против TFTP

Симптом-паттерн: PXE-клиент получает IP, шлёт RRQ за pxelinux.0, но данные до
клиента не долетают; экран чёрный; в dnsmasq.log после RRQ тишина (нет sent).
Причина: TFTP принимает запрос на udp 69, а отвечает данными с плавающих эфемерных
портов; stateful-фаервол default-deny без парсера не связывает ответ с запросом и
дроппает первый DATA-блок. DHCP иммунитет, потому что его ответ идёт с фиксированной
пары 67→68.
Проверка: `lsmod | grep nf_conntrack_tftp`.
Лечение: `modprobe nf_conntrack_tftp` и закрепление в /etc/modules-load.d/; как
вторая линия — tftp-portrange в dnsmasq и явное правило nft на диапазон.
Урок: см. ADR-0002; эту мину нельзя поймать при написании конфига — она проявляется
только на живом тесте, поэтому проверяется до теста, а не после.

---

## I2.2 findings (Ansible on ALT p10)
- control Ansible = 2.9.27: FQCN `ansible.builtin.*` недоступен (появился в 2.10); hostname/timezone/lineinfile/authorized_key = core → короткие имена; скоуп синтаксиса = 2.9.
- group_vars резолвится относительно каталога inventory ИЛИ playbook, НЕ корня проекта → держим в `inventory/group_vars/`.
- playbook в `playbooks/` не видит `roles/` → `[defaults] roles_path = ./roles`.
- SSH по паролю требует sshpass на control; после первого прогона — key-based (authorized_key), `-k` только bootstrap.
- scm даёт `allow_su`, не sudo → первый прогон `become_method=su` (root-pw); bootstrap sudo drop-in добавить в base для флота.
- inventory authority: имя из резерва `dhcp-host` по MAC (перебивает client-sent hostname), присутствие из leases, фильтр `lab-*` отсекает эфемерных PXE-клиентов.
- lab-компромисс: root/localadm = единый слабый пароль; Фаза 5 Vault + Фаза 6 hardening; SSH root-login выключен.

---

## I2.3 findings (chrony + сеть на ALT p10)
- dnsmasq `port=0` + resolvconf: dnsmasq регистрирует себя как `lo.dnsmasq` → nameserver 127.0.0.1; `interface_order='lo.*'` ставит его первым. При выключенном DNS это мёртвый резолвер → chrony pool = «unknown address» → local stratum 8. Состояние ALT: `/run/resolvconf/interfaces/` (не `interface`), генерация `/var/resolv/etc/resolv.conf`. Фикс: `resolvconf -d lo.dnsmasq` + регистрация NAT-iface.
- chronyd резолвит имена источников при старте: после починки DNS нужен restart, иначе источники остаются unknown.
- local reference mode маскируется: `Leap Normal`, `System time ~0`, `Root delay 0` — это самоотсылка. Признак = `Reference ID 7F7F0101`.
- chrony-иерархия требует явного allow UDP/123: PXE-ruleset имел только {67,68,69} при `input policy drop` → DC `TX>0/RX=0`, prov `chronyc clients` пуст, демон при этом слушает. Фикс: scoped accept на enp0s8 из lab-подсети.
- stratum = hop-счёт, не точность. Reach octal: 17 = 4 успешных опроса из 8, 377 = все.
- На будущих клиентах DC тоже понадобится inbound UDP/123 — заложить сразу.

---

## ALT openresolv: мёртвый резолвер `lo.dnsmasq` при dnsmasq `port=0` (I2.3)

### Симптом
После поднятия chrony-иерархии prov не синхронизировался с внешним пулом:
`chronyc tracking` → `Reference ID: 7F7F0101`, `Stratum: 8`, `Leap status: Normal`;
`chronyc activity` → `0 sources online … 8 sources with unknown address`;
`chronyc sources -v` → пустая таблица. При этом egress по IP жив (`ping 1.1.1.1` ok).

### Замеры (доказательная цепочка)
```bash
cat /etc/resolv.conf                  # nameserver 127.0.0.1  (мёртвый)
ss -lnup | grep ':53 '                # пусто: на 127.0.0.1:53 никто не слушает
getent hosts pool.ntp.org             # пусто: резолв не работает
ls /run/resolvconf/interfaces/        # lo.dnsmasq
cat /run/resolvconf/interfaces/lo.dnsmasq   # nameserver 127.0.0.1
grep interface_order /etc/resolvconf.conf   # 'lo lo[0-9]* lo.*' → lo.* первым
ls -l /etc/resolv.conf                # hardlink-близнец: /var/resolv/etc/resolv.conf
```

### Корневая причина (механика)
1. Упаковка dnsmasq при старте публикует себя как локальный резолвер:
   `resolvconf -a lo.dnsmasq` → `/run/resolvconf/interfaces/lo.dnsmasq = nameserver 127.0.0.1`.
2. Но DNS-функция dnsmasq выключена (`port=0`, ADR-0003: порт 53 зарезервирован под Samba AD)
   → регистрация **ложная**: слушателя на :53 нет.
3. `interface_order='lo … lo.*'` ставит `lo.dnsmasq` **первым** при слиянии →
   сгенерированный `/etc/resolv.conf` = мёртвый `127.0.0.1`.
4. glibc платит timeout на мёртвом первом nameserver → резолв падает →
   chrony pool = «unknown address» → 0 online → `local stratum 8` fallback.
5. `/run` = tmpfs: регистрации умирают при reboot; выживает **хук**, пересоздающий их.
   Поэтому ручной `resolvconf -d lo.dnsmasq` — одноразовый: после reboot яд вернулся.

### Фикс
- Скорая помощь: `resolvconf -d lo.dnsmasq; resolvconf -a enp0s3 < /etc/net/ifaces/enp0s3/resolv.conf; resolvconf -u`.
- Устойчиво (codified): oneshot-юнит `resolvfix.service` (`After=network-online.target dnsmasq.service`),
   скрипт `/usr/local/sbin/resolvfix.sh` делает `-d lo.dnsmasq` + `-a enp0s3` + `-u` при каждой загрузке.
- Источник истины DNS для NAT-интерфейса: `/etc/net/ifaces/enp0s3/resolv.conf` (`nameserver 10.0.2.3`).
- Всё занесено в зеркало `configs/lab-prov-01/{usr/local/sbin,etc/systemd/system,net/ifaces/enp0s3}`;
   применение — `rsync -av configs/lab-prov-01/ /` (bootstrap-коробка, не Ansible-роль).

### Приёмка
Reboot **без ручных шагов**: `/etc/resolv.conf = nameserver 10.0.2.3`;
`chronyc tracking` → Reference ID реального сервера (не `7F7F0101`), stratum 3, Reach 377.

### Правило / BP
- **codify-or-lose:** manual-фикс не переживает reboot; codified (nftables) — пережил.
   Приёмка персистентности = reboot без ручных шагов.
- **Не правь generated-файл:** `/etc/resolv.conf` генерируется openresolv; правь источник
   (per-iface resolv.conf / регистрации), а не результат.
- **Тихий режим chrony:** в `local stratum` поля `Leap Normal`, `System time ~0`, `Root delay 0`
   самоотсылочны и маскируют отсутствие upstream; признак = `Reference ID 7F7F0101`.
- **Трёхслойная изоляция резолва:** `dig @<server>` (сервер/сеть) → `getent hosts` (локальный конфиг+NSS)
   → поведение приложения (chrony резолвит при старте → нужен restart после починки DNS).

### Артефакты
`configs/lab-prov-01/usr/local/sbin/resolvfix.sh`,
`configs/lab-prov-01/etc/systemd/system/resolvfix.service`,
`configs/lab-prov-01/net/ifaces/enp0s3/resolv.conf`; ADR-0003 (port=0), ADR-0004, ADR-0005.

---

## nftables default-deny: chrony-иерархия требует явного allow UDP/123 (I2.3)

### Симптом
DC не синхронизировался от prov: `chronyc sources -v` → `^? lab-prov-01`, Reach 0;
`chronyc ntpdata 192.168.100.10` → `Total TX 8 / Total RX 0` (отправляет, ответов нет).

### Замеры
```bash
# на prov
chronyc clients                 # пусто: запросы не доходят до демона
ss -lnup | grep ':123'          # chronyd слушает 0.0.0.0:123 (демон жив)
nft list ruleset                # input policy drop; udp allow только {67,68,69}
```

### Корневая причина
PXE-ruleset Фазы 1 (ADR-0002, default-deny) разрешал на `enp0s8` только DHCP/TFTP/HTTP.
NTP (UDP/123) не был заложен → пакеты DC дропались в `input` **до** chronyd.
Конфиг chrony при этом корректен (`allow 192.168.100.0/24` есть) — демон разрешает,
firewall нет. Симптом-подпись: `TX>0/RX=0` + пустой `chronyc clients` + слушающий демон.

### Фикс
Scoped-правило (только lab-интерфейс + lab-подсеть + UDP/123):
```
iifname "enp0s8" ip saddr 192.168.100.0/24 udp dport 123 accept
```
Занесено в `configs/lab-prov-01/etc/nftables/nftables.nft`; валидация `nft -c -f` до применения (ADR-0004).

### Приёмка
prov `chronyc clients` показывает 192.168.100.20; dc `^* lab-prov-01`, Reach 377, `Total RX > 0`.

### Правило / BP
- Новая служба = **явное правило firewall**, а не надежда на «само пойдёт»; default-deny требует
   добавлять allow осознанно и scoped (интерфейс+подсеть+порт).
- На будущих клиентах (VM3/4 → DC) на **DC** тоже понадобится inbound UDP/123 — заложить сразу.

---

## I2.3: приёмка chrony-иерархии (evidence post-reboot)

Цепочка: `yandex ntppool (2) → lab-prov-01 (3) → lab-dc-01 (4)`.
- prov: Reference ID реального пула, stratum 3, 4 источника Reach 377, `^*` выбран, poll ~65 с.
- dc: Reference ID `C0A8640A` (lab-prov-01), stratum 4, `^* lab-prov-01` Reach 377,
  `System time` ~4 мкс; `chronyc waitsync 60` → try 1, correction ~4 мкс → exit 0.
- Kerberos-гейт: взаимный skew dc↔prov ≪ 5 мин.
- Immediately-after-reboot `RMS offset`/`Residual freq`/`Skew` повышены — транзиенты step'а,
  затухают; текущая ошибка = `System time`, гейт = `waitsync`.
- DC переживает мёртвый DNS на prov, т.к. его upstream — IP (`server 192.168.100.10`),
  а имя `lab-prov-01` есть в `/etc/hosts` (резолв не требуется).
