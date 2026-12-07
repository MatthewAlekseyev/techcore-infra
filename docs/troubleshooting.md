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
