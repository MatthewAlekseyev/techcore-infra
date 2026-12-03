#!/usr/bin/env python3
"""Dynamic Ansible inventory from dnsmasq DHCP leases (TechCore lab).

Источники истины:
  - leases dnsmasq      -> какие машины живы и их IP/MAC
  - dhcp-host (резервы) -> авторитетное ИМЯ по MAC (перебивает client-sent hostname)
Управляемый флот = имена с префиксом 'lab-' (эфемерные PXE-клиенты отсекаются).
Путь leases выводится из системы: env -> dhcp-leasefile -> /proc fd -> defaults.
"""
import json, os, re, glob, subprocess


def find_leases():
    env = os.environ.get('DNSMASQ_LEASES')
    if env and os.path.isfile(env):
        return env
    try:
        for line in open('/etc/dnsmasq.conf'):
            line = line.split('#')[0].strip()
            if line.startswith('dhcp-leasefile'):
                p = line.split('=', 1)[1].strip()
                if os.path.isfile(p):
                    return p
    except OSError:
        pass
    try:
        pid = subprocess.check_output(['pidof', 'dnsmasq'], text=True).split()[0]
        for fd in glob.glob('/proc/%s/fd/*' % pid):
            try:
                tgt = os.readlink(fd)
            except OSError:
                continue
            if os.path.isfile(tgt) and 'lease' in tgt:
                return tgt
    except Exception:
        pass
    for p in ('/var/lib/dnsmasq/dnsmasq.leases',
              '/var/lib/misc/dnsmasq.leases',
              '/var/lib/dnsmasq/leases'):
        if os.path.isfile(p):
            return p
    return None


def read_reserved():
    """mac(lower) -> авторитетное имя из dhcp-host."""
    res = {}
    try:
        for line in open('/etc/dnsmasq.conf'):
            line = line.split('#')[0].strip()
            if line.startswith('dhcp-host'):
                parts = line.split('=', 1)[1].split(',')
                if len(parts) >= 3:
                    res[parts[0].strip().lower()] = parts[2].strip()
    except OSError:
        pass
    return res


LEASE = re.compile(
    r'^\d+\s+([0-9a-fA-F:]{17})\s+(\d+\.\d+\.\d+\.\d+)\s+(\S+)(?:\s+(\S+))?\s*$'
)


def main():
    inv = {
        '_meta': {'hostvars': {}},
        'all': {'children': ['prov', 'lab', 'dc']},
        'prov': {'hosts': ['lab-prov-01']},
        'lab': {'hosts': []},
        'dc': {'hosts': []},
    }
    # control/manage-узел: статика .10, не DHCP -> добавляем явно
    inv['_meta']['hostvars']['lab-prov-01'] = {
        'ansible_host': '192.168.100.10',
        'ansible_connection': 'local',
    }

    reserved = read_reserved()
    path = find_leases()
    if path:
        for line in open(path):
            m = LEASE.match(line.strip())
            if not m:
                continue
            mac, ip, name, _cid = m.groups()
            # авторитет имени = резерв по MAC (лечит client-sent zt-node)
            name = reserved.get(mac.lower(), name)
            if name in ('*', ''):
                name = 'host-' + mac.replace(':', '')
            # управляем только флотом lab-*; эфемерные клиенты мимо
            if not name.startswith('lab-'):
                continue
            hv = {'ansible_host': ip, 'mac': mac, 'ansible_user': 'localadm'}
            inv['_meta']['hostvars'][name] = hv
            inv['lab']['hosts'].append(name)
            if name.startswith('lab-dc'):
                inv['dc']['hosts'].append(name)
    print(json.dumps(inv, indent=2))


main()
